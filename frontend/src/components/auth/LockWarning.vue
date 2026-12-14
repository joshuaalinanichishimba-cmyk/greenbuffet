<!--
  "Are you still working?" (1.49.0, management accounts only). Shown in the
  last minute before the screen locks itself. Locking keeps everything on
  screen; only the person unlocks it again.
-->
<script setup lang="ts">
import { keepWorking, lockNow, lockWarning } from '../../services/presence'
import { session } from '../../stores/session'
</script>

<template>
  <div v-if="lockWarning > 0 && !session.locked.value" class="warn" role="alertdialog" aria-modal="false"
       aria-labelledby="lw-title" aria-describedby="lw-text">
    <h2 id="lw-title">Are you still working?</h2>
    <p id="lw-text">For your security, your workspace will lock in <b>{{ lockWarning }}</b> {{ lockWarning === 1 ? 'second' : 'seconds' }}. Your work will stay open.</p>
    <div class="row">
      <button type="button" class="btn btn-primary" @click="keepWorking">Continue working</button>
      <button type="button" class="btn btn-ghost" @click="lockNow">Lock now</button>
    </div>
  </div>
</template>

<style scoped>
.warn { position: fixed; right: 16px; bottom: 16px; z-index: 240; width: min(360px, calc(100% - 32px));
  background: var(--paper); color: var(--ink); border: 1px solid var(--line); border-left: 5px solid var(--green);
  border-radius: 14px; padding: 1rem 1.1rem; box-shadow: var(--shadow); display: grid; gap: .5rem; }
h2 { font-size: 1.05rem; margin: 0; }
p { margin: 0; line-height: 1.45; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; }
</style>
