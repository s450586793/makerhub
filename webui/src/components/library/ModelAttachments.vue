<template>
  <section class="model-section model-attachments">
    <h2 class="model-section__title">附件</h2>

    <div class="model-attachments__card surface">
      <div v-if="errorText" class="error-banner" role="alert">
        <span class="error-banner__text">{{ errorText }}</span>
      </div>

      <div v-if="!groupedAttachments.length" class="model-attachments__empty">
        暂无附件
      </div>

      <div v-else class="model-attachments__groups">
        <div
          v-for="group in groupedAttachments"
          :key="group.label"
          class="attachment-group"
        >
          <h3 class="attachment-group__title">{{ group.label }}</h3>
          <ul class="attachment-group__list">
            <li
              v-for="item in group.items"
              :key="item.id"
              class="attachment-row"
            >
              <a
                :href="item.download_url"
                download
                class="attachment-row__link"
              >
                <Paperclip :size="14" aria-hidden="true" />
                <span>{{ item.name }}</span>
              </a>

              <div class="attachment-row__actions">
                <span v-if="item.size > 0" class="attachment-row__size">
                  {{ formatBytes(item.size) }}
                </span>
                <button
                  v-if="item.origin === 'manual'"
                  type="button"
                  class="btn attachment-row__delete"
                  data-test="delete-attachment"
                  :disabled="busy"
                  @click="onDelete(item.id)"
                >
                  <Trash2 :size="14" aria-hidden="true" />
                  <span>{{ deletingId === item.id ? "删除中..." : "删除" }}</span>
                </button>
              </div>
            </li>
          </ul>
        </div>
      </div>

      <form class="attachment-upload" @submit.prevent="onUpload">
        <div class="attachment-upload__fields">
          <input
            ref="fileInputRef"
            type="file"
            class="attachment-upload__file"
            :disabled="busy"
            @change="onFileChange"
          />
          <input
            v-model="uploadName"
            type="text"
            class="attachment-upload__input"
            data-test="upload-name"
            placeholder="附件名称（可选）"
            :disabled="busy"
          />
          <select
            v-model="uploadCategory"
            class="attachment-upload__select"
            data-test="upload-category"
            :disabled="busy"
          >
            <option
              v-for="cat in CATEGORY_OPTIONS"
              :key="cat.value"
              :value="cat.value"
            >
              {{ cat.label }}
            </option>
          </select>
        </div>

        <button
          type="button"
          class="btn btn--primary"
          data-test="upload"
          :disabled="uploading || !selectedFile"
          @click="onUpload"
        >
          <Upload :size="14" aria-hidden="true" />
          <span>{{ uploading ? "上传中..." : "上传附件" }}</span>
        </button>
      </form>
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from "vue";
import { Paperclip, Trash2, Upload } from "@lucide/vue";
import { deleteAttachment, uploadAttachment } from "../../api/library.js";

const CATEGORY_OPTIONS = [
  { value: "assembly", label: "组装图" },
  { value: "guide", label: "组装指南" },
  { value: "manual", label: "使用手册" },
  { value: "bom", label: "BOM 清单" },
  { value: "other", label: "附件文件" },
];

const props = defineProps({
  modelKey: {
    type: [String, Number],
    required: true,
  },
  attachments: {
    type: Array,
    default: () => [],
  },
});

const emit = defineEmits(["changed"]);

const fileInputRef = ref(null);
const selectedFile = ref(null);
const uploadName = ref("");
const uploadCategory = ref("other");
const uploading = ref(false);
const deletingId = ref(null);
const errorText = ref("");

const busy = computed(() => uploading.value || deletingId.value !== null);

const groupedAttachments = computed(() => {
  const map = new Map();
  for (const item of props.attachments || []) {
    const label = item.category_label || "附件文件";
    if (!map.has(label)) {
      map.set(label, []);
    }
    map.get(label).push(item);
  }
  return Array.from(map.entries()).map(([label, items]) => ({
    label,
    items,
  }));
});

function formatBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function formatError(err, fallback) {
  const message = err?.message || fallback;
  return err?.code ? `${message} (${err.code})` : message;
}

function onFileChange(event) {
  const files = event?.target?.files;
  selectedFile.value = files && files.length > 0 ? files[0] : null;
  errorText.value = "";
}

async function onUpload() {
  if (!selectedFile.value || busy.value) return;
  errorText.value = "";
  uploading.value = true;
  try {
    const created = await uploadAttachment(props.modelKey, selectedFile.value, {
      name: uploadName.value.trim(),
      category: uploadCategory.value,
    });
    emit("changed", [...(props.attachments || []), created]);
    selectedFile.value = null;
    uploadName.value = "";
    uploadCategory.value = "other";
    if (fileInputRef.value) {
      fileInputRef.value.value = "";
    }
  } catch (err) {
    errorText.value = formatError(err, "上传附件失败");
  } finally {
    uploading.value = false;
  }
}

async function onDelete(id) {
  if (busy.value) return;
  errorText.value = "";
  deletingId.value = id;
  try {
    await deleteAttachment(props.modelKey, id);
    emit(
      "changed",
      (props.attachments || []).filter((item) => item.id !== id),
    );
  } catch (err) {
    errorText.value = formatError(err, "删除附件失败");
  } finally {
    deletingId.value = null;
  }
}
</script>

<style scoped>
.model-attachments {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.model-section__title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}

.model-attachments__card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-4);
}

.error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--danger);
  border-radius: var(--radius-md);
  background: var(--danger-soft);
  color: var(--danger);
}

.model-attachments__empty {
  color: var(--muted);
  font-size: var(--text-sm);
}

.model-attachments__groups {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.attachment-group__title {
  margin: 0 0 var(--space-2);
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--muted);
}

.attachment-group__list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.attachment-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
}

.attachment-row__link {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
  color: var(--brand);
  font-weight: 500;
  word-break: break-all;
}

.attachment-row__link:hover {
  text-decoration: underline;
}

.attachment-row__actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}

.attachment-row__size {
  color: var(--muted);
  font-size: var(--text-xs);
}

.attachment-row__delete {
  padding: 0 var(--space-2);
  color: var(--danger);
}

.attachment-upload {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px solid var(--border);
}

.attachment-upload__fields {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  flex: 1 1 auto;
}

.attachment-upload__input,
.attachment-upload__select {
  height: 36px;
  padding: 0 var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: var(--text);
  font-size: var(--text-sm);
}

.attachment-upload__input {
  min-width: 160px;
}
</style>
