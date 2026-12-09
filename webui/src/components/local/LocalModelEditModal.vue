<template>
  <div
    v-if="open"
    class="local-modal"
    role="dialog"
    aria-modal="true"
    aria-label="编辑本地模型"
    @click.self="emit('close')"
  >
    <div class="surface local-modal__panel">
      <div class="local-modal__header">
        <h2 class="local-modal__title">编辑本地模型</h2>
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

      <p v-if="errorMessage" class="form-error" role="alert" data-test="modal-error">
        {{ errorMessage }}
      </p>
      <p v-if="statusMessage" class="form-success" role="status" data-test="modal-status">
        {{ statusMessage }}
      </p>

      <div class="local-modal__body">
        <section class="local-modal__section">
          <h3 class="local-modal__section-title">基本信息</h3>
          <div class="settings-form">
            <label class="form-field">
              <span class="form-field__label">模型标题</span>
              <input
                v-model="title"
                data-test="edit-title-input"
                type="text"
                placeholder="输入模型标题"
              />
            </label>

            <label class="form-field">
              <span class="form-field__label">模型说明</span>
              <textarea
                v-model="description"
                data-test="edit-description-input"
                rows="4"
                placeholder="输入模型说明或 HTML 描述"
              />
            </label>

            <div class="form-actions">
              <button
                type="button"
                class="btn btn--primary"
                data-test="save-meta-btn"
                :disabled="busy || !title.trim()"
                @click="onSaveMetadata"
              >
                <Save :size="15" aria-hidden="true" />
                <span>{{ savingMeta ? "保存中..." : "保存信息" }}</span>
              </button>
            </div>
          </div>
        </section>

        <section class="local-modal__section">
          <div class="local-modal__section-head">
            <h3 class="local-modal__section-title">模型文件 ({{ files.length }})</h3>
            <label class="btn local-modal__upload-btn">
              <Upload :size="14" aria-hidden="true" />
              <span>上传文件</span>
              <input
                data-test="upload-file-input"
                type="file"
                class="sr-only"
                :disabled="busy"
                @change="onUploadFile"
              />
            </label>
          </div>

          <div v-if="files.length === 0" class="local-modal__empty">暂无模型文件</div>
          <ul v-else class="local-modal__list">
            <li v-for="file in files" :key="file.id" class="local-modal__item">
              <div class="local-modal__item-main">
                <FileBox :size="15" aria-hidden="true" />
                <span class="local-modal__item-name">{{ file.name || file.title }}</span>
                <span class="local-modal__item-meta">
                  {{ file.kind }} · {{ formatSize(file.size) }}
                </span>
              </div>
              <button
                type="button"
                class="btn local-modal__danger-btn"
                :data-test="`delete-file-${file.id}`"
                :disabled="busy"
                @click="onDeleteFile(file.id)"
              >
                <Trash2 :size="14" aria-hidden="true" />
                <span>删除</span>
              </button>
            </li>
          </ul>
        </section>

        <section class="local-modal__section">
          <div class="local-modal__section-head">
            <h3 class="local-modal__section-title">图片与封面 ({{ images.length }})</h3>
            <label class="btn local-modal__upload-btn">
              <ImagePlus :size="14" aria-hidden="true" />
              <span>上传图片</span>
              <input
                data-test="upload-image-input"
                type="file"
                accept="image/*"
                class="sr-only"
                :disabled="busy"
                @change="onUploadImage"
              />
            </label>
          </div>

          <div v-if="images.length === 0" class="local-modal__empty">暂无展示图片</div>
          <div v-else class="local-modal__images">
            <div
              v-for="(img, idx) in images"
              :key="img.id || img.rel_path || img.url || idx"
              class="local-modal__image-card"
            >
              <img
                v-if="img.url"
                :src="img.url"
                :alt="img.rel_path || `图片 ${idx + 1}`"
                class="local-modal__thumb"
              />
              <div class="local-modal__image-actions">
                <button
                  type="button"
                  class="btn"
                  :data-test="`set-cover-${idx}`"
                  :disabled="busy || !resolveImageRelPath(img)"
                  @click="onSetCover(img)"
                >
                  <Star :size="13" aria-hidden="true" />
                  <span>{{ isCover(img) ? "当前封面" : "设为封面" }}</span>
                </button>
                <button
                  type="button"
                  class="btn local-modal__danger-btn"
                  :data-test="`delete-image-${idx}`"
                  :disabled="busy || !resolveImageRelPath(img)"
                  @click="onDeleteImage(img)"
                >
                  <Trash2 :size="13" aria-hidden="true" />
                  <span>删除</span>
                </button>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { FileBox, ImagePlus, Save, Star, Trash2, Upload, X } from "@lucide/vue";
import {
  deleteLocalModelFile,
  deleteLocalModelImage,
  setLocalCoverImage,
  updateLocalMetadata,
  uploadLocalModelFile,
  uploadLocalModelImage,
} from "../../api/localImport.js";

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  model: {
    type: Object,
    default: null,
  },
});

const emit = defineEmits(["close", "saved"]);

const title = ref("");
const description = ref("");
const files = ref([]);
const images = ref([]);
const coverRel = ref("");
const savingMeta = ref(false);
const actionBusy = ref(false);
const errorMessage = ref("");
const statusMessage = ref("");

const busy = computed(() => savingMeta.value || actionBusy.value);
const modelKey = computed(() => props.model?.id ?? props.model?.key ?? "");

function syncFromModel() {
  const m = props.model || {};
  title.value = m.title || "";
  description.value = m.description ?? m.description_html ?? "";
  files.value = Array.isArray(m.files) ? [...m.files] : [];
  images.value = Array.isArray(m.images)
    ? [...m.images]
    : Array.isArray(m.gallery)
      ? [...m.gallery]
      : [];
  coverRel.value = m.cover_rel || "";
  errorMessage.value = "";
  statusMessage.value = "";
}

watch(
  () => [props.open, props.model],
  ([isOpen]) => {
    if (isOpen) {
      syncFromModel();
    }
  },
  { immediate: true },
);

function resolveImageRelPath(img) {
  if (!img) return "";
  if (img.rel_path) return img.rel_path;
  const url = String(img.url || "");
  const marker = "/images/";
  const idx = url.indexOf(marker);
  if (idx !== -1) {
    return decodeURIComponent(url.slice(idx + 1));
  }
  return "";
}

function isCover(img) {
  const rel = resolveImageRelPath(img);
  if (coverRel.value && rel) {
    return coverRel.value === rel;
  }
  return img.kind === "cover";
}

function formatSize(bytes) {
  const value = Number(bytes || 0);
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

async function onSaveMetadata() {
  if (!modelKey.value || busy.value) return;
  savingMeta.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const updated = await updateLocalMetadata(modelKey.value, {
      title: title.value.trim(),
      description: description.value,
    });
    statusMessage.value = "模型信息已保存";
    emit("saved", updated);
  } catch (err) {
    errorMessage.value = err?.message || "保存模型信息失败";
  } finally {
    savingMeta.value = false;
  }
}

async function onUploadFile(event) {
  const file = event.target?.files?.[0];
  if (event.target) event.target.value = "";
  if (!file || !modelKey.value || busy.value) return;
  actionBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const created = await uploadLocalModelFile(modelKey.value, file);
    files.value = [...files.value, created];
    statusMessage.value = "文件已上传";
    emit("saved", { ...props.model, files: files.value });
  } catch (err) {
    errorMessage.value = err?.message || "上传文件失败";
  } finally {
    actionBusy.value = false;
  }
}

async function onDeleteFile(fileId) {
  if (!modelKey.value || busy.value) return;
  actionBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    await deleteLocalModelFile(modelKey.value, fileId);
    files.value = files.value.filter((f) => f.id !== fileId);
    statusMessage.value = "文件已删除";
    emit("saved", { ...props.model, files: files.value });
  } catch (err) {
    errorMessage.value = err?.message || "删除文件失败";
  } finally {
    actionBusy.value = false;
  }
}

async function onUploadImage(event) {
  const file = event.target?.files?.[0];
  if (event.target) event.target.value = "";
  if (!file || !modelKey.value || busy.value) return;
  actionBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const created = await uploadLocalModelImage(modelKey.value, file);
    images.value = [...images.value, created];
    statusMessage.value = "图片已上传";
    emit("saved", { ...props.model, images: images.value });
  } catch (err) {
    errorMessage.value = err?.message || "上传图片失败";
  } finally {
    actionBusy.value = false;
  }
}

async function onSetCover(img) {
  const relPath = resolveImageRelPath(img);
  if (!relPath || !modelKey.value || busy.value) return;
  actionBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const updated = await setLocalCoverImage(modelKey.value, relPath);
    coverRel.value = updated?.cover_rel || relPath;
    statusMessage.value = "已设为封面";
    emit("saved", updated);
  } catch (err) {
    errorMessage.value = err?.message || "设置封面失败";
  } finally {
    actionBusy.value = false;
  }
}

async function onDeleteImage(img) {
  const relPath = resolveImageRelPath(img);
  if (!relPath || !modelKey.value || busy.value) return;
  actionBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await deleteLocalModelImage(modelKey.value, relPath);
    images.value = images.value.filter((item) => resolveImageRelPath(item) !== relPath);
    if (res && "cover_rel" in res) {
      coverRel.value = res.cover_rel || "";
    }
    statusMessage.value = "图片已删除";
    emit("saved", { ...props.model, images: images.value, cover_rel: coverRel.value });
  } catch (err) {
    errorMessage.value = err?.message || "删除图片失败";
  } finally {
    actionBusy.value = false;
  }
}
</script>

<style scoped>
.local-modal {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-4);
  background: rgba(0, 0, 0, 0.56);
}

.local-modal__panel {
  width: min(720px, 100%);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-5);
  overflow-y: auto;
  border-radius: var(--radius-lg);
}

.local-modal__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
}

.local-modal__title {
  margin: 0;
  font-size: var(--text-lg);
}

.local-modal__body {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
}

.local-modal__section {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding-top: var(--space-4);
  border-top: 1px solid var(--border);
}

.local-modal__section:first-child {
  padding-top: 0;
  border-top: none;
}

.local-modal__section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
}

.local-modal__section-title {
  margin: 0;
  font-size: var(--text-base);
}

.local-modal__upload-btn {
  cursor: pointer;
}

.local-modal__empty {
  color: var(--muted);
  font-size: var(--text-xs);
}

.local-modal__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.local-modal__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
}

.local-modal__item-main {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
}

.local-modal__item-name {
  font-size: var(--text-sm);
  word-break: break-all;
}

.local-modal__item-meta {
  color: var(--muted);
  font-size: var(--text-xs);
  white-space: nowrap;
}

.local-modal__images {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: var(--space-3);
}

.local-modal__image-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
}

.local-modal__thumb {
  width: 100%;
  height: 110px;
  object-fit: cover;
  border-radius: var(--radius-sm);
  background: var(--cover-bg);
}

.local-modal__image-actions {
  display: flex;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.local-modal__danger-btn {
  color: var(--danger);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
