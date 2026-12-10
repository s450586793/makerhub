<template>
  <div
    v-if="open"
    class="share-dialog"
    role="dialog"
    aria-modal="true"
    :aria-label="mode === 'receive' ? '导入分享码' : '分享模型'"
    @click.self="emit('close')"
  >
    <div class="surface share-dialog__panel">
      <div class="share-dialog__header">
        <h2 class="share-dialog__title">
          {{ mode === "receive" ? "导入分享码" : "分享模型" }}
        </h2>
        <button
          type="button"
          class="btn"
          aria-label="关闭"
          :disabled="busy"
          @click="emit('close')"
        >
          <X :size="15" aria-hidden="true" />
          <span>关闭</span>
        </button>
      </div>

      <p v-if="errorMessage" class="form-error" role="alert" data-test="share-dialog-error">
        {{ errorMessage }}
      </p>
      <p v-if="statusMessage" class="form-success" role="status" data-test="share-dialog-status">
        {{ statusMessage }}
      </p>

      <div v-if="mode === 'receive'" class="share-dialog__body">
        <label class="form-field">
          <span class="form-field__label">分享码（MH3. 开头）</span>
          <textarea
            v-model="shareCodeInput"
            data-test="share-code-input"
            rows="3"
            placeholder="粘贴其他 MakerHub 实例生成的 MH3. 分享码"
          />
        </label>

        <div class="form-actions">
          <button
            type="button"
            class="btn"
            data-test="preview-share-btn"
            :disabled="busy || !shareCodeInput.trim()"
            @click="onPreview"
          >
            {{ previewing ? "解析中..." : "预览内容" }}
          </button>
          <button
            type="button"
            class="btn btn--primary"
            data-test="import-share-btn"
            :disabled="busy || !shareCodeInput.trim() || (previewResult && !previewResult.can_import)"
            @click="onImport"
          >
            {{ importing ? "导入中..." : "确认导入" }}
          </button>
        </div>

        <div v-if="previewResult?.manifest" class="share-dialog__preview surface">
          <div class="share-dialog__preview-meta">
            <span>分享 ID：{{ previewResult.manifest.share_id || "-" }}</span>
            <span>模型数：{{ previewResult.manifest.model_count ?? 0 }}</span>
            <span>文件数：{{ previewResult.manifest.file_count ?? 0 }}</span>
          </div>
          <p v-if="!previewResult.can_import" class="form-error">
            本地已存在相同模型（重复 {{ previewResult.duplicate_count || 0 }} 项），不可重复导入。
          </p>
          <ul v-if="previewResult.manifest.models?.length" class="share-dialog__list">
            <li
              v-for="(item, idx) in previewResult.manifest.models"
              :key="item.id || idx"
              class="share-dialog__list-item"
            >
              <strong>{{ item.title || "未命名模型" }}</strong>
              <span>{{ item.file_count ?? 0 }} 个文件</span>
            </li>
          </ul>
        </div>
      </div>

      <div v-else class="share-dialog__body">
        <div class="share-dialog__options">
          <label class="form-field">
            <span class="form-field__label">有效期（天）</span>
            <input
              v-model.number="createOptions.expires_days"
              data-test="share-expires-days"
              type="number"
              min="1"
              max="90"
            />
          </label>

          <div class="share-dialog__checks">
            <label class="share-dialog__check">
              <input v-model="createOptions.include_model_files" type="checkbox" />
              <span>包含模型文件</span>
            </label>
            <label class="share-dialog__check">
              <input v-model="createOptions.include_images" type="checkbox" />
              <span>包含预览图</span>
            </label>
            <label class="share-dialog__check">
              <input v-model="createOptions.include_attachments" type="checkbox" />
              <span>包含附件</span>
            </label>
            <label class="share-dialog__check">
              <input v-model="createOptions.include_comments" type="checkbox" />
              <span>包含评论</span>
            </label>
          </div>
        </div>

        <div class="form-actions">
          <button
            type="button"
            class="btn btn--primary"
            data-test="create-share-btn"
            :disabled="busy || !modelKeys.length"
            @click="onCreate"
          >
            {{ creating ? "生成中..." : "生成分享码" }}
          </button>
        </div>

        <div v-if="createdShare" class="share-dialog__result">
          <div class="share-dialog__result-meta">
            <span>共 {{ createdShare.model_count ?? modelKeys.length }} 个模型</span>
            <span>{{ createdShare.file_count ?? 0 }} 个文件</span>
            <span v-if="createdShare.expires_at">过期时间：{{ createdShare.expires_at }}</span>
          </div>
          <div class="share-dialog__code-row">
            <code class="share-dialog__code" data-test="created-share-code">
              {{ createdShare.share_code }}
            </code>
            <button
              type="button"
              class="btn"
              data-test="copy-share-code-btn"
              @click="onCopyShareCode"
            >
              {{ copied ? "已复制" : "复制分享码" }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from "vue";
import { X } from "@lucide/vue";
import {
  createShare,
  importShare,
  previewShareImport,
} from "../../api/sharing.js";

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: {
    type: String,
    default: "create",
    validator: (v) => v === "create" || v === "receive",
  },
  modelKeys: { type: Array, default: () => [] },
});

const emit = defineEmits(["close", "imported"]);

const shareCodeInput = ref("");
const previewResult = ref(null);
const createdShare = ref(null);
const previewing = ref(false);
const importing = ref(false);
const creating = ref(false);
const copied = ref(false);
const errorMessage = ref("");
const statusMessage = ref("");

const createOptions = reactive({
  expires_days: 7,
  include_images: true,
  include_model_files: true,
  include_attachments: true,
  include_comments: false,
});

const busy = computed(() => previewing.value || importing.value || creating.value);

watch(
  () => [props.open, props.mode],
  ([isOpen]) => {
    if (!isOpen) return;
    errorMessage.value = "";
    statusMessage.value = "";
    copied.value = false;
    previewResult.value = null;
    createdShare.value = null;
  },
);

async function onPreview() {
  const code = shareCodeInput.value.trim();
  if (!code || busy.value) return;
  previewing.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    previewResult.value = await previewShareImport(code);
  } catch (err) {
    previewResult.value = null;
    errorMessage.value = err?.message || "解析分享码失败";
  } finally {
    previewing.value = false;
  }
}

async function onImport() {
  const code = shareCodeInput.value.trim();
  if (!code || busy.value) return;
  importing.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const result = await importShare(code);
    statusMessage.value = result?.message || "分享模型导入成功。";
    emit("imported", result);
  } catch (err) {
    errorMessage.value = err?.message || "导入分享模型失败";
  } finally {
    importing.value = false;
  }
}

async function onCreate() {
  if (!props.modelKeys.length || busy.value) return;
  creating.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  copied.value = false;
  try {
    createdShare.value = await createShare(props.modelKeys, {
      expires_days: Number(createOptions.expires_days) || 7,
      include_images: Boolean(createOptions.include_images),
      include_model_files: Boolean(createOptions.include_model_files),
      include_attachments: Boolean(createOptions.include_attachments),
      include_comments: Boolean(createOptions.include_comments),
    });
    statusMessage.value = createdShare.value?.message || "分享码已生成。";
  } catch (err) {
    createdShare.value = null;
    errorMessage.value = err?.message || "生成分享码失败";
  } finally {
    creating.value = false;
  }
}

async function onCopyShareCode() {
  const code = createdShare.value?.share_code;
  if (!code) return;
  try {
    await navigator.clipboard?.writeText(code);
    copied.value = true;
  } catch {
    errorMessage.value = "复制失败，请手动复制分享码。";
  }
}
</script>

<style scoped>
.share-dialog {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(0, 0, 0, 0.56);
}

.share-dialog__panel {
  width: min(560px, 100%);
  max-height: 90vh;
  overflow-y: auto;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.share-dialog__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.share-dialog__title {
  margin: 0;
  font-size: 18px;
}

.share-dialog__body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.share-dialog__options {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.share-dialog__checks {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 18px;
}

.share-dialog__check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
}

.share-dialog__preview,
.share-dialog__result {
  padding: 12px;
  border-radius: 8px;
  border: 1px solid var(--border-color, rgba(255, 255, 255, 0.12));
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.share-dialog__preview-meta,
.share-dialog__result-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 13px;
  color: var(--text-muted, #9aa4b2);
}

.share-dialog__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.share-dialog__list-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 14px;
}

.share-dialog__code-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.share-dialog__code {
  flex: 1;
  min-width: 0;
  word-break: break-all;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.25);
  font-size: 13px;
}
</style>
