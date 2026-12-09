<template>
  <div class="site-proxy-form">
    <div class="site-proxy-form__row">
      <input
        v-model="proxyInput"
        type="text"
        class="input site-proxy-form__input"
        :placeholder="placeholderText"
        :disabled="busy"
        aria-label="站点代理地址"
      />
      <div class="site-proxy-form__actions">
        <button
          type="button"
          class="btn"
          data-test="test"
          :disabled="busy"
          @click="onTest"
        >
          {{ testing ? "测试中" : "测试" }}
        </button>
        <button
          type="button"
          class="btn btn--primary"
          data-test="save"
          :disabled="busy"
          @click="onSave"
        >
          {{ saving ? "保存中" : "保存" }}
        </button>
        <button
          type="button"
          class="btn"
          data-test="direct"
          :disabled="busy"
          @click="onDirect"
        >
          改为直连
        </button>
      </div>
    </div>

    <p v-if="testMessage" :class="testOk ? 'form-success' : 'form-error'">
      {{ testMessage }}
    </p>
    <p v-if="errorMessage" class="form-error">
      {{ errorMessage }}
    </p>
  </div>
</template>

<script setup>
import { computed, ref } from "vue";
import { saveProxy, testProxy } from "../../api/accounts.js";
import { describeError } from "../common/errorCopy.js";

const props = defineProps({
  site: {
    type: String,
    required: true,
  },
  configured: {
    type: Boolean,
    default: false,
  },
  display: {
    type: String,
    default: null,
  },
});

const emit = defineEmits(["saved", "error"]);

const proxyInput = ref("");
const testing = ref(false);
const saving = ref(false);
const testMessage = ref("");
const testOk = ref(false);
const errorMessage = ref("");

const busy = computed(() => testing.value || saving.value);
const placeholderText = computed(
  () => props.display || "直连（不使用代理）",
);

function normalizedProxy() {
  const trimmed = proxyInput.value.trim();
  return trimmed === "" ? null : trimmed;
}

function formatErrorCopy(code) {
  const copy = describeError(code);
  return `${copy.reason}：${copy.action}`;
}

async function onTest() {
  testMessage.value = "";
  errorMessage.value = "";
  testing.value = true;
  try {
    const res = await testProxy(props.site, normalizedProxy());
    if (res?.ok) {
      testOk.value = true;
      testMessage.value = `代理可用（${res.elapsed_ms} ms）`;
    } else {
      testOk.value = false;
      testMessage.value = describeError(res?.code).reason;
    }
  } catch (err) {
    testOk.value = false;
    testMessage.value = describeError(err?.code).reason;
    emit("error", err);
  } finally {
    testing.value = false;
  }
}

async function submitProxy(value, clearInput = false) {
  testMessage.value = "";
  errorMessage.value = "";
  saving.value = true;
  try {
    const res = await saveProxy(props.site, value);
    if (clearInput) {
      proxyInput.value = "";
    }
    if (res?.site) {
      emit("saved", res.site);
    }
    if (res?.apply_error) {
      errorMessage.value = formatErrorCopy(res.apply_error.code);
    }
  } catch (err) {
    errorMessage.value = formatErrorCopy(err?.code);
    emit("error", err);
  } finally {
    saving.value = false;
  }
}

function onSave() {
  return submitProxy(normalizedProxy(), false);
}

function onDirect() {
  return submitProxy(null, true);
}
</script>

<style scoped>
.site-proxy-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.site-proxy-form__row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.site-proxy-form__input {
  flex: 1 1 220px;
  min-width: 180px;
}

.site-proxy-form__actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}
</style>
