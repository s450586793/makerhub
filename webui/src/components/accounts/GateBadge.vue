<template>
  <span :class="['gate-badge', `is-${state}`]">
    <span class="gate-badge__kind">{{ kindLabel }}</span>
    <span class="gate-badge__state">{{ stateLabel }}</span>
    <span v-if="retryTime" class="gate-badge__retry">{{ retryTime }}</span>
  </span>
</template>

<script setup>
import { computed } from "vue";
import { gateStateLabel } from "../common/errorCopy.js";

const props = defineProps({
  kind: {
    type: String,
    required: true,
    validator: (v) => v === "browse" || v === "three_mf",
  },
  gate: {
    type: Object,
    default: () => ({ state: "unknown" }),
  },
});

const state = computed(() => props.gate?.state || "unknown");
const kindLabel = computed(() => (props.kind === "browse" ? "浏览" : "3MF"));
const stateLabel = computed(() => gateStateLabel(state.value));

const retryTime = computed(() => {
  if (state.value !== "rate_limited" || !props.gate?.retry_at) {
    return "";
  }
  const date = new Date(props.gate.retry_at);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
});
</script>

<style scoped>
.gate-badge {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  padding: 2px var(--space-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  color: var(--muted);
  font-size: var(--text-xs);
  font-weight: 500;
  white-space: nowrap;
}

.gate-badge__kind {
  color: var(--text);
  font-weight: 600;
}

.gate-badge.is-ok {
  background: var(--brand-soft);
  border-color: var(--brand);
  color: var(--brand);
}

.gate-badge.is-ok .gate-badge__kind {
  color: var(--brand);
}

.gate-badge.is-verification_required,
.gate-badge.is-cloudflare_challenge,
.gate-badge.is-rate_limited {
  border-color: var(--color-warning);
  color: var(--color-warning);
}

.gate-badge.is-auth_expired {
  background: var(--danger-soft);
  border-color: var(--danger);
  color: var(--danger);
}

.gate-badge.is-auth_expired .gate-badge__kind {
  color: var(--danger);
}

.gate-badge__retry {
  font-variant-numeric: tabular-nums;
}
</style>
