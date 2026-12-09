<!--
  The connection line on the sign-in page (1.41.0): says plainly what is
  wrong (no internet, server starting, server not answering, system
  unavailable) only when there is evidence for it, keeps checking with
  back-off, and has a Retry connection button. Hidden when all is well.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue'
import Icon from '../Icon.vue'
import { CONN_TEXT, checkingNow, conn, retryNow, stopWatching, watchConnection } from '../../services/connection'

onMounted(watchConnection)
onBeforeUnmount(stopWatching)
const tone = computed(() => (conn.value === 'checking' || conn.value === 'starting' ? 'info' : 'warn'))
const icon = computed(() => (conn.value === 'offline' || conn.value === 'unreachable' ? 'wifiOff' : 'info'))
</script>

<template>
  <div v-if="conn !== 'ok'" class="alert conn" :class="tone" role="status" aria-live="polite" data-conn :data-state="conn">
    <Icon :name="icon" :size="18" />
    <span>
      <span v-if="conn === 'checking' || conn === 'starting'" class="spinner" aria-hidden="true" />
      {{ CONN_TEXT[conn] }}
    </span>
    <button v-if="conn !== 'checking'" type="button" class="retry" :disabled="checkingNow" @click="retryNow">
      {{ checkingNow ? 'Checking…' : 'Retry connection' }}</button>
  </div>
</template>

<style scoped>
.conn { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
.conn > span { flex: 1 1 12rem; }
.retry { border: 1px solid currentColor; background: transparent; color: inherit; border-radius: 8px;
  padding: 0.3rem 0.7rem; font-weight: 600; cursor: pointer; font-family: inherit; min-height: 36px; }
</style>
