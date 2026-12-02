<!--
  Shown before signing out when something would be left behind: a sale open
  on the till, or offline sales not yet sent. Nothing is deleted by signing
  out; the dialog says what happens to each.
-->
<script setup lang="ts">
import { asking, cancelSignOut, confirmSignOut, openSale, unsent } from '../services/signout'
</script>

<template>
  <div v-if="asking" class="scrim" role="dialog" aria-modal="true" aria-labelledby="so-title" @click.self="cancelSignOut">
    <section class="card box">
      <h2 id="so-title">Sign out now?</h2>
      <ul>
        <li v-if="openSale"><b>A sale is open on the till.</b> Finish or hold it first, or it is lost when you sign out.</li>
        <li v-if="unsent"><b>{{ unsent }} offline sale{{ unsent === 1 ? ' has' : 's have' }} not reached the server yet.</b>
          {{ unsent === 1 ? 'It stays' : 'They stay' }} safely on this device and {{ unsent === 1 ? 'is' : 'are' }} sent the
          next time you sign in here with the internet on. Nothing is deleted.</li>
      </ul>
      <div class="row">
        <button class="btn-ghost" @click="cancelSignOut">Stay signed in</button>
        <button class="btn-danger" @click="confirmSignOut">Sign out anyway</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.scrim { position: fixed; inset: 0; z-index: 200; display: grid; place-items: center; padding: 16px; background: #0008; }
.box { width: min(460px, 100%); display: grid; gap: .8rem; }
.box h2 { margin: 0; }
ul { margin: 0; padding-left: 1.1rem; display: grid; gap: .6rem; }
.row { display: flex; gap: .6rem; justify-content: flex-end; flex-wrap: wrap; }
</style>
