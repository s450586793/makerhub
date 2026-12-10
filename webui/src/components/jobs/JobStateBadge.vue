<template>
  <span class="job-state" :class="`job-state--${state}`">
    <span class="job-state__label">{{ stateLabel }}</span>
    <small v-if="state === 'blocked' && blockedLabel" class="job-state__blocked">
      {{ blockedLabel }}
    </small>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { STATE_LABELS, blockedText } from './format.js'

const props = defineProps({
  state: {
    type: String,
    required: true,
  },
  blockedBy: {
    type: String,
    default: '',
  },
  siteLabel: {
    type: String,
    default: '',
  },
})

const stateLabel = computed(() => STATE_LABELS[props.state] || props.state)
const blockedLabel = computed(() => blockedText(props.blockedBy, props.siteLabel))
</script>

<style scoped>
.job-state {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  padding: 2px 8px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-soft);
  color: var(--muted);
  font-size: var(--text-xs);
  font-weight: 500;
  white-space: nowrap;
}

.job-state--running,
.job-state--succeeded {
  background: var(--brand-soft);
  border-color: var(--brand);
  color: var(--brand);
}

.job-state--failed {
  background: var(--danger-soft);
  border-color: var(--danger);
  color: var(--danger);
}

.job-state--blocked {
  border-color: var(--color-warning);
  color: var(--color-warning);
}

.job-state__blocked {
  font-size: var(--text-xs);
  opacity: 0.9;
}
</style>
