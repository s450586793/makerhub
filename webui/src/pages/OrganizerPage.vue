<template>
  <div class="organizer-page">
    <PageToolbar title="本地整理">
      <button
        type="button"
        class="btn btn--primary"
        data-test="scan-inbox-btn"
        :disabled="scanBusy"
        @click="onScanInbox"
      >
        <FolderSearch :size="15" aria-hidden="true" />
        <span>{{ scanBusy ? "扫描中..." : "扫描 Inbox" }}</span>
      </button>
    </PageToolbar>

    <p v-if="errorMessage" class="form-error" role="alert" data-test="organizer-error">
      {{ errorMessage }}
    </p>
    <p v-if="statusMessage" class="form-success" role="status" data-test="organizer-status">
      {{ statusMessage }}
    </p>

    <div class="organizer-grid">
      <section class="surface organizer-card">
        <div class="organizer-card__head">
          <h2 class="organizer-card__title">上传导入</h2>
          <span class="organizer-card__hint">支持 3MF、STL、OBJ、STEP、ZIP 或文件夹</span>
        </div>

        <div
          class="organizer-dropzone"
          :class="{ 'is-dragover': isDragOver }"
          @dragover.prevent="isDragOver = true"
          @dragleave.prevent="isDragOver = false"
          @drop.prevent="onDrop"
        >
          <UploadCloud :size="24" aria-hidden="true" />
          <p class="organizer-dropzone__text">将文件拖拽到此处，或点击选择文件 / 文件夹</p>
          <div class="form-actions">
            <label class="btn">
              <FilePlus :size="14" aria-hidden="true" />
              <span>选择文件</span>
              <input
                data-test="upload-files-input"
                type="file"
                multiple
                class="sr-only"
                @change="onFilesSelected"
              />
            </label>
            <label class="btn">
              <FolderUp :size="14" aria-hidden="true" />
              <span>选择文件夹</span>
              <input
                data-test="upload-folder-input"
                type="file"
                webkitdirectory
                multiple
                class="sr-only"
                @change="onFilesSelected"
              />
            </label>
          </div>
        </div>

        <div v-if="selectedFiles.length" class="organizer-selected">
          <span>已选择 {{ selectedFiles.length }} 个文件</span>
          <button
            type="button"
            class="btn btn--primary"
            data-test="upload-submit-btn"
            :disabled="uploadBusy"
            @click="onUpload"
          >
            {{ uploadBusy ? "上传中..." : "开始导入" }}
          </button>
        </div>
      </section>

      <section class="surface organizer-card">
        <div class="organizer-card__head">
          <h2 class="organizer-card__title">本地模型合并</h2>
          <span class="organizer-card__hint">将多个本地模型合并到目标模型中</span>
        </div>

        <div v-if="localModels.length < 2" class="organizer-empty">
          至少需要 2 个本地模型才能执行合并
        </div>
        <div v-else class="settings-form">
          <label class="form-field">
            <span class="form-field__label">目标模型（保留）</span>
            <select v-model="mergeTargetKey" data-test="merge-target-select">
              <option value="">请选择目标模型</option>
              <option
                v-for="item in localModels"
                :key="item.id"
                :value="String(item.id)"
              >
                {{ item.title }} (#{{ item.id }})
              </option>
            </select>
          </label>

          <div class="form-field">
            <span class="form-field__label">待合并来源模型（合并后将移除）</span>
            <div class="organizer-merge-list">
              <label
                v-for="item in mergeCandidateSources"
                :key="item.id"
                class="organizer-merge-item"
              >
                <input
                  type="checkbox"
                  :value="String(item.id)"
                  :checked="mergeSourceKeys.includes(String(item.id))"
                  :data-test="`merge-source-${item.id}`"
                  @change="toggleMergeSource(String(item.id), $event.target.checked)"
                />
                <span>{{ item.title }} (#{{ item.id }})</span>
              </label>
            </div>
          </div>

          <div class="form-actions">
            <button
              type="button"
              class="btn btn--primary"
              data-test="merge-submit-btn"
              :disabled="mergeBusy || !mergeTargetKey || mergeSourceKeys.length === 0"
              @click="onMerge"
            >
              <GitMerge :size="15" aria-hidden="true" />
              <span>{{ mergeBusy ? "合并中..." : "合并选中模型" }}</span>
            </button>
          </div>
        </div>
      </section>
    </div>

    <section class="surface organizer-card">
      <div class="organizer-card__head">
        <h2 class="organizer-card__title">整理任务</h2>
        <button
          type="button"
          class="btn"
          data-test="refresh-jobs-btn"
          :disabled="jobsLoading"
          @click="loadJobs"
        >
          <RefreshCw :size="14" aria-hidden="true" />
          <span>{{ jobsLoading ? "刷新中..." : "刷新" }}</span>
        </button>
      </div>

      <div v-if="jobs.length === 0" class="organizer-empty">暂无本地整理任务</div>
      <ul v-else class="organizer-jobs">
        <li v-for="job in jobs" :key="job.id" class="organizer-job">
          <div class="organizer-job__main">
            <span class="organizer-job__id">#{{ job.id }}</span>
            <span class="organizer-job__state">{{ STATE_LABELS[job.state] || job.state }}</span>
            <span class="organizer-job__target">{{ formatJobTarget(job) }}</span>
          </div>
          <span v-if="job.error_message" class="organizer-job__err">
            {{ job.error_message }}
          </span>
        </li>
      </ul>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import {
  FilePlus,
  FolderSearch,
  FolderUp,
  GitMerge,
  RefreshCw,
  UploadCloud,
} from "@lucide/vue";
import PageToolbar from "../components/PageToolbar.vue";
import { STATE_LABELS } from "../components/jobs/format.js";
import { listJobs } from "../api/jobs.js";
import { listModels } from "../api/library.js";
import { mergeLocalModels, scanInbox, uploadLocalFiles } from "../api/localImport.js";

const selectedFiles = ref([]);
const selectedPaths = ref([]);
const isDragOver = ref(false);
const uploadBusy = ref(false);
const scanBusy = ref(false);
const mergeBusy = ref(false);
const jobsLoading = ref(false);
const jobs = ref([]);
const localModels = ref([]);
const mergeTargetKey = ref("");
const mergeSourceKeys = ref([]);
const errorMessage = ref("");
const statusMessage = ref("");

const mergeCandidateSources = computed(() =>
  localModels.value.filter((item) => String(item.id) !== mergeTargetKey.value),
);

function setSelectedFileList(fileList) {
  const list = Array.from(fileList || []);
  selectedFiles.value = list;
  selectedPaths.value = list.map((f) => f.webkitRelativePath || f.name);
}

function onFilesSelected(event) {
  setSelectedFileList(event.target?.files);
}

function onDrop(event) {
  isDragOver.value = false;
  setSelectedFileList(event.dataTransfer?.files);
}

function toggleMergeSource(key, checked) {
  if (checked) {
    if (!mergeSourceKeys.value.includes(key)) {
      mergeSourceKeys.value = [...mergeSourceKeys.value, key];
    }
  } else {
    mergeSourceKeys.value = mergeSourceKeys.value.filter((k) => k !== key);
  }
}

function formatJobTarget(job) {
  const target = job?.target || {};
  return target.source_label || target.inbox_path || target.mode || "本地整理";
}

async function loadJobs() {
  jobsLoading.value = true;
  try {
    const res = await listJobs({ kind: "organize_local", limit: 30 });
    jobs.value = Array.isArray(res?.items) ? res.items : [];
  } catch (err) {
    errorMessage.value = err?.message || "加载整理任务失败";
  } finally {
    jobsLoading.value = false;
  }
}

async function loadLocalModels() {
  try {
    const res = await listModels({ source: "local", limit: 100 });
    localModels.value = Array.isArray(res?.items) ? res.items : [];
  } catch {
    localModels.value = [];
  }
}

async function onUpload() {
  if (!selectedFiles.value.length || uploadBusy.value) return;
  uploadBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await uploadLocalFiles(selectedFiles.value, selectedPaths.value);
    statusMessage.value = `已提交 ${res?.file_count ?? selectedFiles.value.length} 个文件到整理队列`;
    selectedFiles.value = [];
    selectedPaths.value = [];
    await loadJobs();
  } catch (err) {
    errorMessage.value = err?.message || "上传导入失败";
  } finally {
    uploadBusy.value = false;
  }
}

async function onScanInbox() {
  if (scanBusy.value) return;
  scanBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await scanInbox();
    const count = Array.isArray(res?.enqueued) ? res.enqueued.length : 0;
    statusMessage.value = count > 0 ? `已扫描并加入 ${count} 个整理任务` : "Inbox 中暂无新文件";
    await loadJobs();
  } catch (err) {
    errorMessage.value = err?.message || "扫描 Inbox 失败";
  } finally {
    scanBusy.value = false;
  }
}

async function onMerge() {
  if (!mergeTargetKey.value || mergeSourceKeys.value.length === 0 || mergeBusy.value) return;
  mergeBusy.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    await mergeLocalModels(mergeTargetKey.value, mergeSourceKeys.value);
    statusMessage.value = "模型合并完成";
    mergeSourceKeys.value = [];
    await loadLocalModels();
  } catch (err) {
    errorMessage.value = err?.message || "合并模型失败";
  } finally {
    mergeBusy.value = false;
  }
}

onMounted(async () => {
  await Promise.all([loadJobs(), loadLocalModels()]);
});
</script>

<style scoped>
.organizer-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.organizer-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: var(--space-4);
}

.organizer-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-5);
  border-radius: var(--radius-lg);
}

.organizer-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.organizer-card__title {
  margin: 0;
  font-size: var(--text-base);
}

.organizer-card__hint {
  color: var(--muted);
  font-size: var(--text-xs);
}

.organizer-dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
  padding: var(--space-6);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
  text-align: center;
}

.organizer-dropzone.is-dragover {
  border-color: var(--brand);
  background: var(--brand-soft);
}

.organizer-dropzone__text {
  margin: 0;
  color: var(--muted);
  font-size: var(--text-sm);
}

.organizer-selected {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--text-sm);
}

.organizer-merge-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  max-height: 180px;
  overflow-y: auto;
  padding: var(--space-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
}

.organizer-merge-item {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
}

.organizer-empty {
  color: var(--muted);
  font-size: var(--text-sm);
}

.organizer-jobs {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.organizer-job {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
  font-size: var(--text-sm);
}

.organizer-job__main {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}

.organizer-job__id {
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.organizer-job__state {
  font-weight: 500;
}

.organizer-job__err {
  color: var(--danger);
  font-size: var(--text-xs);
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
