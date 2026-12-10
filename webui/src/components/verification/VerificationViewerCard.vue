<template>
  <article class="verification-card">
    <header class="verification-card__header">
      <h3 class="verification-card__title">{{ item.site_label }} · CloakBrowser</h3>
    </header>

    <p class="verification-card__status" role="status">{{ statusMessage }}</p>

    <p v-if="!hasViewerPath" class="verification-viewer__hint">
      未配置 MAKERHUB_CLOAKBROWSER_PUBLIC_URL，请直接在 NAS 上打开 CloakBrowser 完成验证。
    </p>

    <template v-else-if="canEmbed">
      <iframe
        class="verification-viewer__frame"
        :src="item.viewer_path"
        title="CloakBrowser"
        referrerpolicy="no-referrer"
        allow="clipboard-read; clipboard-write"
        @load="handleIframeLoad"
        @error="handleIframeError"
      />
      <a
        class="verification-viewer__link"
        :href="item.viewer_path"
        target="_blank"
        rel="noopener noreferrer"
      >
        在新窗口打开 CloakBrowser
      </a>
    </template>

    <template v-else>
      <p class="verification-viewer__hint">
        无法嵌入 CloakBrowser 窗口，请在新窗口中完成。
      </p>
      <a
        class="verification-viewer__link"
        :href="item.viewer_path"
        target="_blank"
        rel="noopener noreferrer"
      >
        在新窗口打开 CloakBrowser
      </a>
    </template>
  </article>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { apiRequest } from "../../api/client.js";

const VIEWER_LOAD_TIMEOUT_MS = 8000;
const RECHECK_INTERVAL_MS = 20000;

const STATE_MESSAGES = {
  cloudflare_challenge: "请在下方窗口完成 Cloudflare 验证，完成后系统会自动复测。",
  auth_expired: "登录已过期，请在下方窗口重新登录 MakerWorld，完成后系统会自动复测。",
  verification_required: "请在下方窗口打开任一模型完成 MW 验证，完成后系统会自动复测。",
};

const props = defineProps({
  item: {
    type: Object,
    required: true,
  },
});

const degraded = ref(false);
const loaded = ref(false);

let loadTimer = null;
let recheckTimer = null;
let unmounted = false;

const hasViewerPath = computed(() => Boolean(props.item.viewer_path));
const canEmbed = computed(
  () => hasViewerPath.value && props.item.embeddable !== false && !degraded.value,
);
const statusMessage = computed(
  () => STATE_MESSAGES[props.item.state] || STATE_MESSAGES.verification_required,
);

function clearLoadTimer() {
  if (loadTimer !== null) {
    clearTimeout(loadTimer);
    loadTimer = null;
  }
}

function handleIframeLoad() {
  loaded.value = true;
  clearLoadTimer();
}

function handleIframeError() {
  clearLoadTimer();
  degraded.value = true;
}

async function triggerRecheck() {
  if (unmounted) return;
  const path = `/api/verification/${encodeURIComponent(props.item.site)}/recheck`;
  try {
    await apiRequest(path, { method: "POST" });
  } catch {
    // 复测失败静默，下一轮再试
  }
}

function handleVisibilityChange() {
  if (document.visibilityState === "visible") {
    void triggerRecheck();
  }
}

onMounted(() => {
  if (canEmbed.value) {
    loadTimer = setTimeout(() => {
      loadTimer = null;
      if (!unmounted && !loaded.value) {
        degraded.value = true;
      }
    }, VIEWER_LOAD_TIMEOUT_MS);
  }

  recheckTimer = setInterval(() => {
    if (document.visibilityState === "visible") {
      void triggerRecheck();
    }
  }, RECHECK_INTERVAL_MS);

  document.addEventListener("visibilitychange", handleVisibilityChange);
});

onBeforeUnmount(() => {
  unmounted = true;
  clearLoadTimer();
  if (recheckTimer !== null) {
    clearInterval(recheckTimer);
    recheckTimer = null;
  }
  document.removeEventListener("visibilitychange", handleVisibilityChange);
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

.verification-viewer__frame {
  width: 100%;
  height: 560px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md, 6px);
  background: var(--surface-soft);
  display: block;
}

.verification-viewer__hint {
  margin: 0;
  padding: var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md, 6px);
  background: var(--surface-soft);
  color: var(--text);
  font-size: var(--text-sm);
}

.verification-viewer__link {
  align-self: flex-start;
  font-size: var(--text-xs);
  color: var(--brand);
  text-decoration: none;
}

.verification-viewer__link:hover {
  color: var(--brand-strong);
  text-decoration: underline;
}
</style>
