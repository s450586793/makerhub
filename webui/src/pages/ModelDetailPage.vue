<template>
  <div class="model-detail">
    <div class="model-detail__topbar">
      <RouterLink to="/models" class="btn model-detail__back">
        <ArrowLeft :size="16" aria-hidden="true" />
        <span>返回模型库</span>
      </RouterLink>
    </div>

    <div v-if="notFound" class="empty-state surface">
      <p>模型不存在</p>
      <RouterLink to="/models" class="btn btn--primary">返回模型库</RouterLink>
    </div>

    <div v-else-if="loading && !detail" class="empty-state surface">
      <p>正在加载模型详情...</p>
    </div>

    <div v-else-if="loadError && !detail" class="error-banner" role="alert">
      <span class="error-banner__text">{{ loadError }}</span>
      <button type="button" class="btn" @click="loadDetail">重试</button>
    </div>

    <template v-else-if="detail">
      <div v-if="actionError" class="error-banner" role="alert">
        <span class="error-banner__text">{{ actionError }}</span>
      </div>

      <div v-if="toastMessage" class="status-banner surface" role="status" data-test="refresh-toast">
        <span>{{ toastMessage }}</span>
      </div>

      <div v-if="detail.flags?.deleted" class="deleted-banner surface" role="status">
        <span>已在 MakerHub 删除</span>
        <button
          type="button"
          class="btn btn--primary"
          data-test="restore"
          :disabled="flagBusy"
          @click="onRestore"
        >
          <RotateCcw :size="14" aria-hidden="true" />
          <span>恢复</span>
        </button>
      </div>

      <section class="model-hero">
        <div class="model-hero__gallery">
          <ModelGallery :images="detail.gallery || []" :title="detail.title || ''" />
        </div>

        <div class="model-hero__info surface">
          <div class="model-hero__badges">
            <span
              v-if="detail.flags?.source_deleted"
              class="model-hero__badge model-hero__badge--danger"
            >
              源端已删除
            </span>
          </div>

          <h1 class="model-hero__title">{{ detail.title }}</h1>

          <div class="model-hero__meta">
            <span v-if="detail.author?.name" class="model-hero__author">
              作者：{{ detail.author.name }}
            </span>
            <div v-if="detail.sources?.length" class="model-hero__sources">
              <a
                v-for="(src, idx) in detail.sources"
                :key="src.url || idx"
                :href="src.url"
                target="_blank"
                rel="noopener noreferrer"
                class="model-hero__source-link"
              >
                <span>{{ src.site_label || src.url }}</span>
                <ExternalLink :size="13" aria-hidden="true" />
              </a>
            </div>
          </div>

          <div v-if="detail.tags?.length" class="model-hero__tags">
            <span v-for="tag in detail.tags" :key="tag" class="model-hero__tag">
              {{ tag }}
            </span>
          </div>

          <div class="model-hero__actions">
            <button
              type="button"
              class="btn"
              :class="{ 'model-hero__btn--active': detail.flags?.favorite }"
              data-test="flag-favorite"
              :aria-pressed="String(Boolean(detail.flags?.favorite))"
              :disabled="flagBusy"
              @click="onToggleFlag('favorite')"
            >
              <Heart :size="15" aria-hidden="true" />
              <span>收藏</span>
            </button>

            <button
              type="button"
              class="btn"
              :class="{ 'model-hero__btn--active': detail.flags?.printed }"
              data-test="flag-printed"
              :aria-pressed="String(Boolean(detail.flags?.printed))"
              :disabled="flagBusy"
              @click="onToggleFlag('printed')"
            >
              <Printer :size="15" aria-hidden="true" />
              <span>已打印</span>
            </button>

            <button
              type="button"
              class="btn"
              data-test="refresh-source"
              :disabled="refreshBusy"
              @click="onRefreshSource"
            >
              <RefreshCw :size="15" aria-hidden="true" />
              <span>{{ refreshBusy ? "刷新中..." : "刷新源端" }}</span>
            </button>

            <button
              v-if="isLocalModel"
              type="button"
              class="btn"
              data-test="edit-local-model"
              @click="editModalOpen = true"
            >
              <Pencil :size="15" aria-hidden="true" />
              <span>编辑模型</span>
            </button>

            <button
              type="button"
              class="btn"
              data-test="share-model-btn"
              @click="shareDialogOpen = true"
            >
              <Share2 :size="15" aria-hidden="true" />
              <span>分享</span>
            </button>

            <a
              :href="downloadAllUrl(detail.id)"
              download
              class="btn btn--primary"
            >
              <Download :size="15" aria-hidden="true" />
              <span>下载全部</span>
            </a>
          </div>
        </div>
      </section>

      <section class="model-section">
        <h2 class="model-section__title">打印配置与文件</h2>
        <ModelFileList
          :files="detail.files || []"
          :instances="detail.instances || []"
          :busy-file-id="busyFileId"
          @open-bambu="onOpenBambu"
        />
      </section>

      <ModelAttachments
        data-test="attachments-slot"
        :model-key="detail.id"
        :attachments="detail.attachments || []"
        @changed="onAttachmentsChanged"
      />

      <section v-if="detail.description_html" class="model-section">
        <h2 class="model-section__title">模型说明</h2>
        <div class="model-detail__desc surface" v-html="detail.description_html" />
      </section>

      <ModelComments
        v-if="detail.show_comments"
        data-test="comments-slot"
        :model-key="detail.id"
        :total="detail.comments_total || 0"
      />

      <LocalModelEditModal
        :open="editModalOpen"
        :model="detail"
        @close="editModalOpen = false"
        @saved="onLocalModelSaved"
      />

      <ShareDialog
        :open="shareDialogOpen"
        mode="create"
        :model-keys="detail ? [String(detail.id)] : []"
        @close="shareDialogOpen = false"
      />
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";
import {
  ArrowLeft,
  Download,
  ExternalLink,
  Heart,
  Pencil,
  Printer,
  RefreshCw,
  RotateCcw,
  Share2,
} from "@lucide/vue";
import ModelGallery from "../components/library/ModelGallery.vue";
import ModelFileList from "../components/library/ModelFileList.vue";
import ModelAttachments from "../components/library/ModelAttachments.vue";
import ModelComments from "../components/library/ModelComments.vue";
import LocalModelEditModal from "../components/local/LocalModelEditModal.vue";
import ShareDialog from "../components/sharing/ShareDialog.vue";
import {
  createBambuLink,
  downloadAllUrl,
  getModel,
  setFlag,
} from "../api/library.js";
import { refreshModel } from "../api/refresh.js";

const route = useRoute();

const detail = ref(null);
const loading = ref(false);
const notFound = ref(false);
const loadError = ref("");
const actionError = ref("");
const toastMessage = ref("");
const flagBusy = ref(false);
const refreshBusy = ref(false);
const busyFileId = ref(null);
const editModalOpen = ref(false);
const shareDialogOpen = ref(false);

const isLocalModel = computed(
  () => detail.value?.origin === "local" || detail.value?.source === "local",
);

const routeKey = computed(() => {
  const raw = route.params.key;
  return Array.isArray(raw) ? raw.join("/") : String(raw || "");
});

async function loadDetail() {
  const key = routeKey.value;
  if (!key) {
    notFound.value = true;
    return;
  }
  loading.value = true;
  notFound.value = false;
  loadError.value = "";
  actionError.value = "";
  try {
    detail.value = await getModel(key);
  } catch (err) {
    detail.value = null;
    if (err?.status === 404 || err?.code === "model_not_found") {
      notFound.value = true;
    } else {
      loadError.value = err?.message || "加载模型详情失败";
    }
  } finally {
    loading.value = false;
  }
}

async function onToggleFlag(flag) {
  if (!detail.value || flagBusy.value) return;
  const flags = detail.value.flags || (detail.value.flags = {});
  const prev = Boolean(flags[flag]);
  const next = !prev;
  flags[flag] = next;
  actionError.value = "";
  flagBusy.value = true;
  try {
    await setFlag(detail.value.id, flag, next);
  } catch (err) {
    flags[flag] = prev;
    actionError.value = err?.message || "更新状态失败";
  } finally {
    flagBusy.value = false;
  }
}

async function onRestore() {
  if (!detail.value || flagBusy.value) return;
  const flags = detail.value.flags || (detail.value.flags = {});
  const prev = Boolean(flags.deleted);
  flags.deleted = false;
  actionError.value = "";
  flagBusy.value = true;
  try {
    await setFlag(detail.value.id, "deleted", false);
  } catch (err) {
    flags.deleted = prev;
    actionError.value = err?.message || "恢复模型失败";
  } finally {
    flagBusy.value = false;
  }
}

async function onOpenBambu(fileId) {
  if (!detail.value || busyFileId.value !== null) return;
  actionError.value = "";
  busyFileId.value = fileId;
  try {
    const link = await createBambuLink(detail.value.id, fileId);
    const target = `${link.url}&name=${link.file_name}`;
    window.location.href = `bambustudioopen://${encodeURIComponent(target)}`;
  } catch (err) {
    actionError.value = err?.message || "生成 Bambu Studio 链接失败";
  } finally {
    busyFileId.value = null;
  }
}

async function onRefreshSource() {
  if (!detail.value || refreshBusy.value) return;
  actionError.value = "";
  toastMessage.value = "";
  refreshBusy.value = true;
  try {
    await refreshModel(detail.value.id);
    toastMessage.value = "已加入刷新队列";
  } catch (err) {
    actionError.value = err?.message || "刷新源端失败";
  } finally {
    refreshBusy.value = false;
  }
}

function onAttachmentsChanged(nextAttachments) {
  if (detail.value) {
    detail.value.attachments = nextAttachments;
  }
}

async function onLocalModelSaved() {
  await loadDetail();
}

onMounted(loadDetail);
watch(routeKey, (next, prev) => {
  if (next !== prev) loadDetail();
});
</script>

<style scoped>
.model-detail {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.model-detail__topbar {
  display: flex;
  align-items: center;
}

.model-detail__back {
  padding: 0 var(--space-3);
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

.deleted-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-color: var(--color-warning);
}

.status-banner {
  padding: var(--space-3) var(--space-4);
  border-color: var(--brand);
  color: var(--brand);
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-8);
  text-align: center;
  color: var(--muted);
}

.model-hero {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: var(--space-4);
  align-items: start;
}

.model-hero__info {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-5);
}

.model-hero__badges {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.model-hero__badges:empty {
  display: none;
}

.model-hero__badge {
  padding: 2px var(--space-2);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  font-weight: 600;
}

.model-hero__badge--danger {
  background: var(--danger-soft);
  color: var(--danger);
}

.model-hero__title {
  margin: 0;
  font-size: var(--text-xl);
  line-height: 1.3;
  word-break: break-word;
}

.model-hero__meta {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  color: var(--muted);
  font-size: var(--text-sm);
}

.model-hero__sources {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.model-hero__source-link {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  color: var(--brand);
  font-weight: 500;
}

.model-hero__source-link:hover {
  text-decoration: underline;
}

.model-hero__tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.model-hero__tag {
  padding: 2px var(--space-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  color: var(--muted);
  font-size: var(--text-xs);
}

.model-hero__actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.model-hero__btn--active {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--brand-strong);
}

.model-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.model-section__title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}

.model-detail__desc {
  padding: var(--space-5);
  overflow-x: auto;
  line-height: 1.7;
}

.model-detail__desc :deep(img) {
  max-width: 100%;
  height: auto;
  border-radius: var(--radius-md);
}

@media (max-width: 900px) {
  .model-hero {
    grid-template-columns: 1fr;
  }
}
</style>
