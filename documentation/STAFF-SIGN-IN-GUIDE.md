# Signing in at The Green Buffet: staff guide

For everyone, in plain words. Version 1.40.0.

## Cashiers and kitchen staff

**You do not need an email address.** Your manager makes your account with a username (for example
`mary.banda`) or a staff number (for example `GB014`).

### The first time
1. Your manager gives you an **access code** on paper or on their screen, for example `ABCDE-FGH23`.
   It works once, for 24 hours.
2. Open the Green Buffet app. Tap **First time? Use your access code**.
3. Type your username or staff number, then the code.
4. Choose your own password. Nobody else, not even the owners, can ever see it.
5. Choose a six-digit **staff PIN**, type it twice. Not 123456, 000000, the same digit six times or
   digits in a row. Keep it to yourself: everything done with it is recorded under your name.
6. Tap **Save and sign in**.

### Every day, on the restaurant's till
1. The sign-in page opens on **Staff PIN**.
2. Tap your name (or type your username), then tap your six digits on the keypad.
3. You are in, with your own screens only.

Your PIN only works on the restaurant's approved tills. On your phone or any other device, use your
username and password.

### Somewhere else, or if the PIN is not offered
Type your username (or staff number) and password and tap **Sign in**.

### Changing your PIN
Profile → Security → **Change PIN**. You type your password first.

### Leaving the till
- Going on a short break: **Lock screen** (your picture, top right). The screen also locks itself after a
  few minutes without anyone touching it. Unlock it with your PIN (on the till) or your password.
- Someone else taking over: on the locked screen tap **Switch employee**. You are signed out; anything
  left in your till basket waits for you. Your shift and cash drawer are not closed by switching.
- End of the day: **Sign out**.

### Forgot your PIN or password
On the sign-in page tap **Forgot your password or PIN?** → **No email, or forgot your PIN?**, type your
username and choose PIN or password, then **Tell my manager**. Your manager checks it is really you and
either clears your PIN (you then sign in with your password and choose a new one) or gives you a new
access code.

### Too many wrong PINs
After 5 wrong PINs your PIN stops for 15 minutes, then for an hour. After that it is switched off until a
manager resets it. Your password still works.

## Managers

### Adding a cashier or kitchen person
Team → **Sign-in and devices** → **Add a member of staff**: full name, role, a username (and a staff
number if you use them). Email is optional for cashier and kitchen. Tap **Create account** and give the
access code to the person **in person**. It is shown once.

You can add cashier and kitchen accounts only. Owners add managers, accountants, analysts and IT.

### When someone forgot their PIN or password
Their request appears at the top of **Sign-in and devices** under **Asked for help**.
1. Check it is really them: in person, or by calling the number you already have on file. Never trust a
   message alone.
2. **Reset PIN** (forgot the PIN) or **Give access code** (forgot the password, or new device). Type how
   you checked who they are; it is recorded.
3. Their open sessions end.

You cannot see or set anyone's password or PIN, and you cannot reset an owner, manager, accountant, analyst
or IT account. An owner does that.

### Lost or stolen phone
**Remove passkeys** on that person's row, and give them an access code if their password may be known.

## Owners

Everything a manager can do, for every account except the other owner, plus:

- **Sign-in rules** (bottom of Sign-in and devices): which roles may use a PIN (only roles that cannot
  approve money, change settings or see private records: by default Cashier and Kitchen), which roles may
  use passkeys, how many wrong PINs lock a PIN (3 to 10, default 5), and how soon an idle screen locks
  (1, 2, 5, 10 or 15 minutes; 5 is good for counter tills). A password always works for everyone; that
  cannot be switched off. The other owner is told of every change.
- **Tills**: a till must first be registered and approved under **Offline devices** (on the till itself:
  This device → Register). Then, under **Tills for staff PIN sign-in**, tick **Staff may sign in here with
  their PIN**, optionally **Show the staff to pick from**, and optionally limit it to named people.
  Switch PIN sign-in on only for the restaurant's own tills.
- Your own account always uses your password and the emailed code (or a passkey on your own phone). An
  owner never signs in with a PIN.

## Signing in with your phone's fingerprint or face (passkeys)

Anyone whose role allows it can add a passkey: Profile → Security → **Set up device sign-in**, type your
password, then confirm with your phone's or computer's fingerprint, face or screen PIN (the device decides
which). Next time tap **Use your device to sign in securely**.

- The restaurant never receives your fingerprint, face or device PIN. It keeps only a key that checks
  your device's answer.
- **Only set one up on a device that only you use.** Anyone who can unlock that device could use it. On
  the shared till, use your staff PIN instead.
- Lost the phone: remove the passkey (Profile → Security) or ask a manager to.

## IT administrator

- **IT workspace → Security** lists every sign-in event with its severity, time, account, address and
  whether it has been reviewed: wrong PINs, PIN locks, PINs switched off, a PIN tried on a device that is
  not approved, a till that could not prove itself, passkeys added, used, refused or removed, access codes
  given or wrong, help requests, till settings and rule changes. Review each one and note what you found.
- A till paused after many wrong PINs (20 in 15 minutes across everyone) unpauses by itself after 15
  minutes; look at who was trying.
- A till that "could not prove it is the approved till" means its stored key was lost (browser data
  cleared) or someone copied its id: register it again and revoke the old entry.
- You cannot see passwords, PINs or passkeys, and you cannot reset other people's sign-in unless an owner
  gives your role that permission.

## When the internet is down

Nothing above needs changing: the till works offline exactly as before. A cashier whose offline access
was prepared on that till unlocks it with their **offline PIN** (set under This device), checked on the
till itself, for cash sales only. New accounts, access codes, PIN resets, device approvals and passkeys
all need the internet.
