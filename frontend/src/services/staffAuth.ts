/**
 * Staff sign-in without email (1.40.0): PIN sign-in on an approved till,
 * and passkeys (the phone's or computer's own fingerprint, face or device PIN).
 *
 * Nothing secret is kept by the page: the PIN is sent once to the server
 * (over HTTPS) and forgotten; a passkey's private key stays inside the
 * device's own secure hardware. The till's key is the one the offline
 * set-up already made, which the browser never hands over.
 */
import { ref } from 'vue'
import { api, type LoginResult } from './api'
import { loadDevice, proveTill } from './offlineDevice'

export interface TillStatus { known: boolean; name?: string; approved: boolean; quick_login: boolean; staff_list: boolean }
export interface TillPerson { id: string; name: string; role: string; photo_id: string | null }

export const till = ref<TillStatus | null>(null)

/** What this device may offer on the sign-in page. Never throws. */
export async function checkTill(): Promise<TillStatus | null> {
  try {
    const info = await loadDevice()
    if (!info) {
      till.value = null
      return null
    }
    till.value = await api.post<TillStatus>('/auth/till/status', { device_id: info.id })
  } catch {
    till.value = null
  }
  return till.value
}

export async function tillStaff(): Promise<TillPerson[]> {
  const proof = await proveTill()
  if (!proof) return []
  return (await api.post<{ staff: TillPerson[] }>('/auth/till/staff', proof)).staff
}

export async function pinSignIn(account: string, pin: string): Promise<LoginResult> {
  const proof = await proveTill()
  if (!proof) throw new Error('This device has not been approved for staff PIN sign-in.')
  return api.post<LoginResult>('/auth/pin/login', { ...proof, account, pin })
}

export async function pinUnlock(pin: string): Promise<void> {
  const proof = await proveTill()
  if (!proof) throw new Error('PIN unlocking is only for approved tills. Use your password.')
  await api.post('/auth/pin/unlock', { ...proof, pin })
}

// ---- passkeys ---------------------------------------------------------------------

function toBytes(text: string): ArrayBuffer {
  const plain = atob(text.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((text.length + 3) % 4))
  return Uint8Array.from(plain, (c) => c.charCodeAt(0)).buffer
}

function toText(buffer: ArrayBuffer | null | undefined): string {
  if (!buffer) return ''
  let text = ''
  new Uint8Array(buffer).forEach((b) => (text += String.fromCharCode(b)))
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

/** Whether this browser can use passkeys at all (feature detection, not a promise of a fingerprint). */
export function passkeysPossible(): boolean {
  return typeof window !== 'undefined' && window.isSecureContext && !!window.PublicKeyCredential
    && !!navigator.credentials
}

/** Whether this device itself can unlock a passkey (fingerprint, face, device PIN). */
export async function deviceCanUnlock(): Promise<boolean> {
  if (!passkeysPossible()) return false
  try {
    return await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()
  } catch {
    return false
  }
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Json = Record<string, any>

function creationOptions(o: Json): PublicKeyCredentialCreationOptions {
  return {
    ...o,
    challenge: toBytes(o.challenge),
    user: { ...o.user, id: toBytes(o.user.id) },
    excludeCredentials: (o.excludeCredentials ?? []).map((c: Json) => ({ ...c, id: toBytes(c.id) })),
  } as PublicKeyCredentialCreationOptions
}

function requestOptions(o: Json): PublicKeyCredentialRequestOptions {
  return {
    ...o,
    challenge: toBytes(o.challenge),
    allowCredentials: (o.allowCredentials ?? []).map((c: Json) => ({ ...c, id: toBytes(c.id) })),
  } as PublicKeyCredentialRequestOptions
}

function friendly(e: unknown): Error {
  const name = (e as { name?: string })?.name
  if (name === 'NotAllowedError') return new Error('Quick sign-in was cancelled or timed out. Try again, or use your password.')
  if (name === 'InvalidStateError') return new Error('This device is already set up for quick sign-in on your account.')
  if (name === 'SecurityError') return new Error('Quick sign-in only works on the restaurant’s own web address.')
  if (name === 'NotSupportedError') return new Error('This browser or device does not support quick sign-in. Use your password.')
  return e instanceof Error ? e : new Error('The device could not do that.')
}

export async function addPasskey(password: string, name: string): Promise<void> {
  const { options } = await api.post<{ options: Json }>('/auth/passkeys/register/options', { password })
  let cred: PublicKeyCredential | null
  try {
    cred = await navigator.credentials.create({ publicKey: creationOptions(options) }) as PublicKeyCredential | null
  } catch (e) {
    throw friendly(e)
  }
  if (!cred) throw new Error('No passkey was made.')
  const r = cred.response as AuthenticatorAttestationResponse
  await api.post('/auth/passkeys/register', {
    name,
    credential: {
      id: cred.id, rawId: toText(cred.rawId), type: cred.type,
      response: { clientDataJSON: toText(r.clientDataJSON), attestationObject: toText(r.attestationObject),
        transports: r.getTransports?.() ?? [] },
      clientExtensionResults: cred.getClientExtensionResults?.() ?? {},
      authenticatorAttachment: (cred as PublicKeyCredential & { authenticatorAttachment?: string }).authenticatorAttachment ?? null,
    },
  })
}

export async function passkeySignIn(): Promise<LoginResult> {
  const { options } = await api.post<{ options: Json }>('/auth/passkey/options', {})
  let cred: PublicKeyCredential | null
  try {
    cred = await navigator.credentials.get({ publicKey: requestOptions(options) }) as PublicKeyCredential | null
  } catch (e) {
    throw friendly(e)
  }
  if (!cred) throw new Error('No passkey was used.')
  const r = cred.response as AuthenticatorAssertionResponse
  return api.post<LoginResult>('/auth/passkey/verify', {
    credential: {
      id: cred.id, rawId: toText(cred.rawId), type: cred.type,
      response: { clientDataJSON: toText(r.clientDataJSON), authenticatorData: toText(r.authenticatorData),
        signature: toText(r.signature), userHandle: toText(r.userHandle) },
      clientExtensionResults: cred.getClientExtensionResults?.() ?? {},
    },
  })
}

/**
 * 1.49.0: the signed-in person's own quick sign-in, to unlock their locked
 * screen or to confirm it is them before a sensitive change. The server only
 * offers this account's own passkeys and checks the device confirmed the
 * person (fingerprint, face or device PIN). Returns false when this account
 * has no quick sign-in set up.
 */
export async function useOwnPasskey(purpose: 'unlock' | 'confirm'): Promise<boolean> {
  const { passkey } = await api.post<{ passkey: Json | null }>(`/auth/${purpose}/options`, {})
  if (!passkey) return false
  let cred: PublicKeyCredential | null
  try {
    cred = await navigator.credentials.get({ publicKey: requestOptions(passkey) }) as PublicKeyCredential | null
  } catch (e) {
    throw friendly(e)
  }
  if (!cred) throw new Error('No quick sign-in was used.')
  const r = cred.response as AuthenticatorAssertionResponse
  await api.post(`/auth/${purpose}/passkey`, {
    credential: {
      id: cred.id, rawId: toText(cred.rawId), type: cred.type,
      response: { clientDataJSON: toText(r.clientDataJSON), authenticatorData: toText(r.authenticatorData),
        signature: toText(r.signature), userHandle: toText(r.userHandle) },
      clientExtensionResults: cred.getClientExtensionResults?.() ?? {},
    },
  })
  return true
}

/** Owner, manager, accountant, business analyst or IT: the accounts 1.49.0 applies to. */
export function isManagement(roleId: string | undefined | null): boolean {
  return ['owner', 'manager', 'accountant', 'analyst', 'it'].includes(roleId ?? '')
}
