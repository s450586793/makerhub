<template>
  <article class="site-account-card">
    <div class="site-account-card__header">
      <div class="site-account-card__identity">
        <div class="site-account-card__title-row">
          <strong class="site-account-card__label">{{ account.label }}</strong>
          <span class="site-account-card__name">{{ accountName }}</span>
        </div>
        <span v-if="account.web_origin" class="site-account-card__origin">
          {{ account.web_origin }}
        </span>
      </div>

      <div class="site-account-card__gates">
        <GateBadge kind="browse" :gate="account.gates?.browse" />
        <GateBadge kind="three_mf" :gate="account.gates?.three_mf" />
      </div>
    </div>

    <div class="site-account-card__actions">
      <button
        type="button"
        class="btn btn--primary"
        data-test="login"
        :disabled="busy"
        @click="onLogin"
      >
        {{ loggingIn ? "打开中" : "在 CloakBrowser 登录" }}
      </button>
      <button
        type="button"
        class="btn"
        data-test="check"
        :disabled="busy"
        @click="onCheck"
      >
        {{ checking ? "检测中" : "检测" }}
      </button>
      <button
        v-if="isLinked"
        type="button"
        class="btn btn--danger"
        data-test="unlink"
        :disabled="busy"
        @click="onUnlink"
      >
        {{ unlinking ? "解除中" : "解除关联" }}
      </button>
    </div>

    <p v-if="noticeMessage" class="form-hint">
      {{ noticeMessage }}
    </p>
    <p v-if="errorMessage" class="form-error">
      {{ errorMessage }}
    </p>

    <div class="site-account-card__proxy">
      <span class="form-field__label">站点代理</span>
      <SiteProxyForm
        :site="account.key"
        :configured="Boolean(account.proxy?.configured)"
        :display="account.proxy?.display ?? null"
        @saved="onProxySaved"
        @error="onProxyError"
      />
    </div>
  </article>
</template>

<script setup>
import { computed, ref } from "vue";
import {
  checkAccount,
  openLogin,
  unlinkAccount,
} from "../../api/accounts.js";
import { describeError } from "../common/errorCopy.js";
import GateBadge from "./GateBadge.vue";
import SiteProxyForm from "./SiteProxyForm.vue";

const props = defineProps({
  account: {
    type: Object,
    required: true,
  },
});

const emit = defineEmits(["changed"]);

const loggingIn = ref(false);
const checking = ref(false);
const unlinking = ref(false);
const noticeMessage = ref("");
const errorMessage = ref("");

const busy = computed(
  () => loggingIn.value || checking.value || unlinking.value,
);
const isLinked = computed(() => Boolean(props.account?.account));
const accountName = computed(
  () => props.account?.account?.display_name || "未关联",
);

function setError(err) {
  const copy = describeError(err?.code);
  errorMessage.value = `${copy.reason}：${copy.action}`;
}

async function onLogin() {
  noticeMessage.value = "";
  errorMessage.value = "";
  loggingIn.value = true;
  try {
    const res = await openLogin(props.account.key);
    if (res?.viewer_url) {
      window.open(res.viewer_url, "_blank", "noopener");
    } else {
      noticeMessage.value = "未配置 CloakBrowser 公开地址";
    }
  } catch (err) {
    setError(err);
  } finally {
    loggingIn.value = false;
  }
}

async function onCheck() {
  noticeMessage.value = "";
  errorMessage.value = "";
  checking.value = true;
  try {
    const updated = await checkAccount(props.account.key);
    emit("changed", updated);
  } catch (err) {
    setError(err);
  } finally {
    checking.value = false;
  }
}

async function onUnlink() {
  noticeMessage.value = "";
  errorMessage.value = "";
  unlinking.value = true;
  try {
    const updated = await unlinkAccount(props.account.key);
    emit("changed", updated);
  } catch (err) {
    setError(err);
  } finally {
    unlinking.value = false;
  }
}

function onProxySaved(siteView) {
  errorMessage.value = "";
  emit("changed", siteView);
}

function onProxyError() {
  noticeMessage.value = "";
}
</script>

<style scoped>
.site-account-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}

.site-account-card__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.site-account-card__identity {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}

.site-account-card__title-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.site-account-card__label {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text);
}

.site-account-card__name {
  font-size: var(--text-xs);
  color: var(--muted);
}

.site-account-card__origin {
  font-size: var(--text-xs);
  color: var(--muted);
}

.site-account-card__gates {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.site-account-card__actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.site-account-card__proxy {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding-top: var(--space-3);
  border-top: 1px solid var(--border);
}
</style>
