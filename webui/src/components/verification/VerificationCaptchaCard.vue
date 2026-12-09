<template>
  <article class="verification-card">
    <header class="verification-card__header">
      <h3 class="verification-card__title">{{ item.site_label }} · MW 验证</h3>
    </header>

    <p class="verification-card__status" role="status">{{ statusMessage }}</p>

    <p v-if="state?.error_code" class="form-status is-error">
      {{ errorMessage }}
    </p>

    <div ref="captchaContainer" class="verification-captcha" />
  </article>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import * as apiClient from "../../api/client.js";
import { subscribeEvents } from "../../stores/events.js";
import { describeError } from "../common/errorCopy.js";
import { createCaptchaController } from "./captchaController.js";
import { createGeetestFrame } from "./geetestFrame.js";

const REMOUNT_DELAY_MS = 3000;

const STATUS_MESSAGES = {
  challenge: "请完成下方验证",
  expired: "验证已过期，正在重新获取…",
  failed: "验证加载失败，正在准备重试…",
  completed: "验证已通过",
  cancelled: "当前无需验证",
};

const props = defineProps({
  item: {
    type: Object,
    required: true,
  },
});

const emit = defineEmits(["resolved"]);

const captchaContainer = ref(null);
const state = ref(null);

let controller = null;
let frame = null;
let unsubscribeEvents = null;
let remountTimer = null;
let currentChallengeId = null;
let resolvedEmitted = false;
let unmounted = false;

const statusMessage = computed(
  () =>
    state.value?.message ||
    STATUS_MESSAGES[state.value?.status] ||
    "正在加载验证…",
);

const errorMessage = computed(() => {
  const code = state.value?.error_code;
  if (!code) return "";
  const copy = describeError(code);
  return `${copy.reason}（${code}）：${copy.action}`;
});

function destroyFrame() {
  if (frame) {
    frame.destroy();
    frame = null;
  }
}

function clearRemountTimer() {
  if (remountTimer !== null) {
    clearTimeout(remountTimer);
    remountTimer = null;
  }
}

function scheduleRemount(challenge) {
  destroyFrame();
  clearRemountTimer();
  if (unmounted || !challenge) return;
  remountTimer = setTimeout(() => {
    remountTimer = null;
    if (unmounted) return;
    if (
      state.value?.status === "challenge" &&
      state.value?.challenge?.challenge_id === challenge.challenge_id
    ) {
      mountFrame(state.value.challenge);
    }
  }, REMOUNT_DELAY_MS);
}

function mountFrame(challenge) {
  destroyFrame();
  clearRemountTimer();
  if (unmounted || !captchaContainer.value || !challenge) return;
  frame = createGeetestFrame({
    container: captchaContainer.value,
    challenge,
    onSuccess: (proof) => controller?.complete(challenge.challenge_id, proof),
    onClose: () => scheduleRemount(challenge),
    onError: () => scheduleRemount(challenge),
  });
}

function handleStateChange(nextState) {
  if (unmounted || !nextState) return;
  state.value = nextState;

  if (nextState.status === "completed" && !resolvedEmitted) {
    resolvedEmitted = true;
    emit("resolved", nextState);
  }

  if (nextState.status === "challenge" && nextState.challenge) {
    if (nextState.challenge.challenge_id !== currentChallengeId) {
      currentChallengeId = nextState.challenge.challenge_id;
      mountFrame(nextState.challenge);
    }
    return;
  }

  currentChallengeId = null;
  clearRemountTimer();
  destroyFrame();
}

onMounted(() => {
  const request =
    typeof apiClient.request === "function"
      ? apiClient.request
      : (method, path, body) => apiClient.apiRequest(path, { method, body });

  controller = createCaptchaController({
    site: props.item.site,
    request,
    onChange: handleStateChange,
  });
  void controller.start();
  unsubscribeEvents = subscribeEvents(["verification."], (_topic, data) => {
    controller?.applyEvent(data);
  });
});

onBeforeUnmount(() => {
  unmounted = true;
  clearRemountTimer();
  destroyFrame();
  controller?.stop();
  controller = null;
  if (unsubscribeEvents) {
    unsubscribeEvents();
    unsubscribeEvents = null;
  }
});
</script>

<style scoped>
.verification-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg, 8px);
  box-shadow: var(--shadow-1);
}

.verification-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.verification-card__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text);
}

.verification-card__status {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--muted);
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

.verification-captcha {
  width: 100%;
  max-width: 340px;
  height: 404px;
  overflow: hidden;
}

.verification-captcha :deep(.verification-captcha__frame) {
  width: 100%;
  height: 100%;
  border: 0;
  display: block;
}
</style>
