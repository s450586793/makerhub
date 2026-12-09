<template>
  <div v-if="info" class="job-error">
    <span class="job-error__reason">{{ info.reason }}</span>
    <span class="job-error__action">{{ info.action }}</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { describeError } from './errorReasons.js'

const props = defineProps({
  code: {
    type: String,
    default: '',
  },
  error: {
    type: Object,
    default: null,
  },
})

const info = computed(() => describeError(props.code, props.error))
</script>

<style scoped>
.job-error {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: var(--space-1);
  padding: var(--space-1) var(--space-2);
  border-left: 2px solid var(--danger);
  background: var(--danger-soft);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  line-height: 1.4;
}

.job-error__reason {
  color: var(--danger);
  font-weight: 600;
}

.job-error__action {
  color: var(--muted);
}
</style>
