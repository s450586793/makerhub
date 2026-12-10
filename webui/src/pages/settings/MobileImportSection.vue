<template>
  <div class="mobile-import">
    <p class="form-hint">
      用于 iOS 快捷指令等移动端一键导入模型。生成新 Token 后将自动吊销旧的移动端 Token。
    </p>

    <div class="form-actions">
      <button
        type="button"
        class="btn btn--primary"
        data-test="generate-mobile-token-btn"
        :disabled="busy"
        @click="onGenerate"
      >
        {{ generating ? "生成中..." : "生成 / 轮换 Token" }}
      </button>
      <button
        type="button"
        class="btn btn--danger"
        data-test="disable-mobile-token-btn"
        :disabled="busy"
        @click="onDisable"
      >
        {{ disabling ? "停用中..." : "停用移动端导入" }}
      </button>
    </div>

    <div v-if="createdToken" class="mobile-import__secret" data-test="mobile-token-secret">
      <p class="mobile-import__secret-title">
        新 Token（仅显示一次，关闭后不可再查看）
      </p>
      <div class="mobile-import__secret-row">
        <code class="mobile-import__secret-code">{{ createdToken }}</code>
        <div class="form-actions">
          <button
            type="button"
            class="btn"
            data-test="copy-mobile-token-btn"
            @click="onCopy"
          >
            {{ copied ? "已复制" : "复制" }}
          </button>
          <button
            type="button"
            class="btn btn--primary"
            data-test="dismiss-mobile-token-btn"
            @click="onDismiss"
          >
            关闭
          </button>
        </div>
      </div>
    </div>

    <p v-if="tokenPrefix && !createdToken" class="form-hint">
      当前前缀：<code>{{ tokenPrefix }}...</code>（状态：{{ enabled ? "已启用" : "已停用" }}）
    </p>

    <p v-if="statusMessage" class="form-success" role="status">{{ statusMessage }}</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
  </div>
</template>

<script setup>
import { computed, ref } from "vue";
import { disableMobileToken, generateMobileToken } from "../../api/sharing.js";

const createdToken = ref("");
const tokenPrefix = ref("");
const enabled = ref(false);
const copied = ref(false);
const generating = ref(false);
const disabling = ref(false);
const statusMessage = ref("");
const errorMessage = ref("");

const busy = computed(() => generating.value || disabling.value);

async function onGenerate() {
  if (busy.value) return;
  generating.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  copied.value = false;
  try {
    const res = await generateMobileToken(true);
    createdToken.value = res?.token || "";
    tokenPrefix.value = res?.token_prefix || "";
    enabled.value = Boolean(res?.enabled ?? true);
    statusMessage.value = res?.message || "移动端导入 Token 已生成。";
  } catch (err) {
    errorMessage.value = err?.message || "生成移动端 Token 失败";
  } finally {
    generating.value = false;
  }
}

async function onDisable() {
  if (busy.value) return;
  disabling.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await disableMobileToken();
    createdToken.value = "";
    enabled.value = Boolean(res?.enabled ?? false);
    statusMessage.value = res?.message || "移动端导入 Token 已停用。";
  } catch (err) {
    errorMessage.value = err?.message || "停用移动端导入失败";
  } finally {
    disabling.value = false;
  }
}

async function onCopy() {
  if (!createdToken.value) return;
  try {
    await navigator.clipboard?.writeText(createdToken.value);
    copied.value = true;
  } catch {
    errorMessage.value = "复制失败，请手动复制 Token。";
  }
}

function onDismiss() {
  createdToken.value = "";
  copied.value = false;
}
</script>

<style scoped>
.mobile-import {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mobile-import__secret {
  padding: 12px;
  border-radius: 8px;
  border: 1px solid var(--border-color, rgba(255, 255, 255, 0.14));
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mobile-import__secret-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}

.mobile-import__secret-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.mobile-import__secret-code {
  flex: 1;
  min-width: 0;
  word-break: break-all;
  padding: 6px 10px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.25);
}
</style>
