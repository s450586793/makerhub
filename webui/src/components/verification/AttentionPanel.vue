<template>
  <section
    v-if="items.length > 0 || Boolean(error)"
    class="attention-panel"
    :class="{ 'attention-panel--compact': compact }"
    aria-label="需要你处理"
  >
    <h2 class="attention-panel__title">需要你处理</h2>

    <p v-if="error" class="form-status is-error" role="alert">
      {{ error }}
    </p>

    <div v-if="items.length > 0" class="attention-panel__list">
      <template v-for="item in items" :key="item.key">
        <VerificationCaptchaCard
          v-if="item.card === 'captcha'"
          :item="item"
          @resolved="refresh"
        />
        <VerificationViewerCard
          v-else-if="item.card === 'viewer'"
          :item="item"
          @resolved="refresh"
        />
        <p v-else-if="item.card === 'info'" class="attention-panel__info">
          {{ formatInfoText(item) }}
        </p>
      </template>
    </div>
  </section>
</template>

<script setup>
import { useAttention } from "../../stores/attention.js";
import VerificationCaptchaCard from "./VerificationCaptchaCard.vue";
import VerificationViewerCard from "./VerificationViewerCard.vue";

defineProps({
  compact: {
    type: Boolean,
    default: false,
  },
});

const { items, error, refresh } = useAttention();

const shanghaiTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function formatRetryTime(retryAt) {
  if (!retryAt) return "--:--";
  const date = new Date(retryAt);
  if (Number.isNaN(date.getTime())) return "--:--";
  return shanghaiTimeFormatter.format(date);
}

function formatInfoText(item) {
  if (item.state === "rate_limited") {
    return `${item.site_label} 被限流，将于 ${formatRetryTime(item.retry_at)} 自动复测`;
  }
  if (item.state === "rechecking") {
    return `${item.site_label} 正在复测…`;
  }
  return `${item.site_label || ""} ${item.state || ""}`.trim();
}
</script>

<style scoped>
.attention-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg, 8px);
  box-shadow: var(--shadow-1);
}

.attention-panel__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text);
}

.attention-panel__list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.attention-panel--compact {
  gap: var(--space-2);
  padding: var(--space-3);
}

.attention-panel--compact .attention-panel__list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: var(--space-2);
}

.attention-panel__info {
  margin: 0;
  padding: var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md, 6px);
  background: var(--surface-soft);
  color: var(--text);
  font-size: var(--text-sm);
}

.form-status.is-error {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--danger);
  border-radius: var(--radius-md, 6px);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--text-xs);
}
</style>
