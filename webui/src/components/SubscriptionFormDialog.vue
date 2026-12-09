<template>
  <div
    v-if="open"
    class="sub-dialog"
    role="dialog"
    aria-modal="true"
    :aria-label="isEdit ? '编辑订阅' : '新建订阅'"
    @click.self="emit('close')"
  >
    <div class="surface sub-dialog__panel">
      <div class="sub-dialog__header">
        <h2 class="sub-dialog__title">{{ isEdit ? "编辑订阅" : "新建订阅" }}</h2>
        <button
          type="button"
          class="btn"
          aria-label="关闭"
          :disabled="submitting"
          @click="emit('close')"
        >
          关闭
        </button>
      </div>

      <form class="settings-form" data-test="submit" @submit.prevent="onSubmit">
        <label class="form-field">
          <span class="form-field__label">来源链接</span>
          <input
            v-model.trim="form.url"
            data-test="url-input"
            type="text"
            placeholder="粘贴作者主页、收藏夹或合集链接"
            required
          />
        </label>

        <label class="form-field">
          <span class="form-field__label">订阅名称</span>
          <input
            v-model.trim="form.name"
            type="text"
            placeholder="留空则自动识别"
          />
        </label>

        <div class="form-field">
          <span class="form-field__label">同步周期 (Cron)</span>
          <CronField v-model="form.cron" />
        </div>

        <div class="sub-dialog__checks">
          <label class="tokens__permission-item">
            <input v-model="form.enabled" type="checkbox" />
            <span>启用定时同步</span>
          </label>
          <label v-if="!isEdit" class="tokens__permission-item">
            <input v-model="form.initialize_from_source" type="checkbox" />
            <span>首次同步从源端初始化</span>
          </label>
        </div>

        <p v-if="errorMessage" class="form-error" data-test="form-error">{{ errorMessage }}</p>

        <div class="form-actions">
          <button
            type="submit"
            class="btn btn--primary"
            :disabled="submitting"
          >
            {{ submitting ? "保存中..." : isEdit ? "保存修改" : "创建订阅" }}
          </button>
          <button
            type="button"
            class="btn"
            :disabled="submitting"
            @click="emit('close')"
          >
            取消
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from "vue";
import CronField from "./CronField.vue";
import { createSubscription, updateSubscription } from "../api/subscriptions.js";

const ERROR_MESSAGES = {
  subscription_duplicate: "该来源已订阅",
  subscription_url_unsupported: "不支持的链接，请粘贴作者主页、收藏夹或合集链接",
  invalid_cron: "cron 无效或间隔小于 30 分钟",
};

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  subscription: {
    type: Object,
    default: null,
  },
  defaults: {
    type: Object,
    default: () => ({}),
  },
});

const emit = defineEmits(["saved", "close"]);

const submitting = ref(false);
const errorMessage = ref("");
const form = reactive({
  url: "",
  name: "",
  cron: "0 */6 * * *",
  enabled: true,
  initialize_from_source: true,
});

const isEdit = computed(() => Boolean(props.subscription && props.subscription.id !== undefined));

function resetForm() {
  errorMessage.value = "";
  const d = props.defaults || {};
  if (isEdit.value) {
    const s = props.subscription;
    form.url = s.url || "";
    form.name = s.name || "";
    form.cron = s.cron || d.cron || "0 */6 * * *";
    form.enabled = s.enabled ?? true;
    form.initialize_from_source = s.initialize_from_source ?? false;
    return;
  }
  form.url = "";
  form.name = "";
  form.cron = d.cron || "0 */6 * * *";
  form.enabled = d.enabled ?? true;
  form.initialize_from_source = d.initialize_from_source ?? true;
}

watch(
  () => [props.open, props.subscription],
  () => {
    if (props.open) {
      resetForm();
    }
  },
  { immediate: true },
);

function mapError(err) {
  if (err?.code && ERROR_MESSAGES[err.code]) {
    return ERROR_MESSAGES[err.code];
  }
  return err?.message || "保存订阅失败";
}

async function onSubmit() {
  submitting.value = true;
  errorMessage.value = "";
  try {
    const result = isEdit.value
      ? await updateSubscription(props.subscription.id, {
          name: form.name,
          cron: form.cron,
          enabled: form.enabled,
          url: form.url,
        })
      : await createSubscription({
          url: form.url,
          name: form.name,
          cron: form.cron,
          enabled: form.enabled,
          initialize_from_source: form.initialize_from_source,
        });
    emit("saved", result);
    emit("close");
  } catch (err) {
    errorMessage.value = mapError(err);
  } finally {
    submitting.value = false;
  }
}
</script>

<style scoped>
.sub-dialog {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-4);
  background: rgba(0, 0, 0, 0.56);
}

.sub-dialog__panel {
  width: 100%;
  max-width: 520px;
  padding: var(--space-5);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.sub-dialog__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
}

.sub-dialog__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
}

.sub-dialog__checks {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-4);
}
</style>
