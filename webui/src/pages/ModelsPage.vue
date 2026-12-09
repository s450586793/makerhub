<template>
  <div class="models-page">
    <PageToolbar title="模型库">
      <div class="models-page__stats">
        <span>共 {{ total }}</span>
        <span>筛选 {{ filteredTotal }}</span>
      </div>

      <button
        v-if="selecting"
        type="button"
        class="btn btn--danger"
        data-test="delete-selected"
        :disabled="selectedIds.size === 0 || deleting"
        @click="onBulkDelete"
      >
        {{ deleting ? "删除中" : "删除所选" }}
      </button>

      <button
        type="button"
        class="btn"
        data-test="toggle-select"
        @click="toggleSelectMode"
      >
        {{ selecting ? "取消选择" : "选择" }}
      </button>
    </PageToolbar>

    <ModelFilterBar
      :model-value="filters"
      :source-counts="sourceCounts"
      @update:model-value="onFiltersChange"
      @reset="onReset"
    />

    <div v-if="errorMsg" class="error-banner" role="alert">
      <span class="error-banner__text">{{ errorMsg }}</span>
      <button
        v-if="loadFailed"
        type="button"
        class="btn"
        data-test="retry-load"
        @click="retryLoad"
      >
        重试
      </button>
    </div>

    <div v-if="items.length" class="models-grid">
      <ModelCard
        v-for="item in items"
        :key="item.id"
        :model="item"
        :selectable="selecting"
        :selected="selectedIds.has(item.id)"
        :busy="busyIds.has(item.id) || deleting"
        @toggle-flag="(flag, val) => onToggleFlag(item, flag, val)"
        @select="(checked) => onSelect(item.id, checked)"
        @restore="() => onRestore(item)"
      />
    </div>

    <div v-else-if="!loading && !loadFailed" class="empty-state surface">
      <p>没有匹配的模型</p>
    </div>

    <div v-else-if="loading && !items.length" class="empty-state surface">
      <p>正在加载模型...</p>
    </div>

    <div v-if="hasMore" class="models-page__footer">
      <button
        type="button"
        class="btn"
        data-test="load-more"
        :disabled="loading"
        @click="loadMore"
      >
        {{ loading ? "加载中..." : "加载更多" }}
      </button>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import PageToolbar from "../components/PageToolbar.vue";
import ModelFilterBar from "../components/library/ModelFilterBar.vue";
import ModelCard from "../components/library/ModelCard.vue";
import {
  filtersToParams,
  listModels,
  setFlag,
  softDelete,
} from "../api/library.js";

const PAGE_SIZE = 48;
const DEFAULT_FILTERS = {
  q: "",
  source: "all",
  tag: "",
  author: "",
  status: "",
  sort: "collectDate",
};

function readFiltersFromQuery(query = {}) {
  const str = (val, fallback = "") =>
    typeof val === "string" ? val : fallback;
  return {
    q: str(query.q),
    source: str(query.source, DEFAULT_FILTERS.source) || DEFAULT_FILTERS.source,
    tag: str(query.tag),
    author: str(query.author),
    status: str(query.status),
    sort: str(query.sort, DEFAULT_FILTERS.sort) || DEFAULT_FILTERS.sort,
  };
}

function buildRouteQuery(filters) {
  const query = {};
  if (filters.q) query.q = filters.q;
  if (filters.source && filters.source !== DEFAULT_FILTERS.source) {
    query.source = filters.source;
  }
  if (filters.tag) query.tag = filters.tag;
  if (filters.author) query.author = filters.author;
  if (filters.status) query.status = filters.status;
  if (filters.sort && filters.sort !== DEFAULT_FILTERS.sort) {
    query.sort = filters.sort;
  }
  return query;
}

function formatError(err, fallback = "请求失败") {
  const msg = err?.message || fallback;
  return err?.code ? `${msg} (${err.code})` : msg;
}

const route = useRoute();
const router = useRouter();

const filters = ref(readFiltersFromQuery(route.query));
const items = ref([]);
const total = ref(0);
const filteredTotal = ref(0);
const hasMore = ref(false);
const sourceCounts = ref({});
const currentPage = ref(1);

const loading = ref(false);
const loadFailed = ref(false);
const errorMsg = ref("");

const selecting = ref(false);
const selectedIds = ref(new Set());
const busyIds = ref(new Set());
const deleting = ref(false);

let activeController = null;

async function loadPage(pageNum, { append = false } = {}) {
  activeController?.abort();
  const controller = new AbortController();
  activeController = controller;

  loading.value = true;
  loadFailed.value = false;
  if (!append) {
    errorMsg.value = "";
  }

  try {
    const params = {
      ...filtersToParams(filters.value),
      page: pageNum,
      page_size: PAGE_SIZE,
    };
    const res = await listModels(params);
    if (controller.signal.aborted) return;

    const nextItems = Array.isArray(res?.items) ? res.items : [];
    items.value = append ? [...items.value, ...nextItems] : nextItems;
    total.value = res?.total ?? 0;
    filteredTotal.value = res?.filtered_total ?? 0;
    hasMore.value = Boolean(res?.has_more);
    sourceCounts.value = res?.source_counts ?? {};
    currentPage.value = pageNum;
  } catch (err) {
    if (controller.signal.aborted) return;
    loadFailed.value = true;
    errorMsg.value = formatError(err, "加载模型列表失败");
  } finally {
    if (!controller.signal.aborted) {
      loading.value = false;
    }
  }
}

function applyFilters(nextFilters) {
  filters.value = { ...DEFAULT_FILTERS, ...nextFilters };
  selectedIds.value = new Set();
  void router.replace({ query: buildRouteQuery(filters.value) });
  void loadPage(1, { append: false });
}

function onFiltersChange(nextFilters) {
  applyFilters(nextFilters);
}

function onReset() {
  applyFilters(DEFAULT_FILTERS);
}

function loadMore() {
  if (loading.value || !hasMore.value) return;
  void loadPage(currentPage.value + 1, { append: true });
}

function retryLoad() {
  const target = items.value.length ? currentPage.value : 1;
  void loadPage(target, { append: items.value.length > 0 });
}

function toggleSelectMode() {
  selecting.value = !selecting.value;
  if (!selecting.value) {
    selectedIds.value = new Set();
  }
}

function onSelect(id, checked) {
  const next = new Set(selectedIds.value);
  if (checked) {
    next.add(id);
  } else {
    next.delete(id);
  }
  selectedIds.value = next;
}

function setItemBusy(id, busy) {
  const next = new Set(busyIds.value);
  if (busy) {
    next.add(id);
  } else {
    next.delete(id);
  }
  busyIds.value = next;
}

async function onToggleFlag(item, flag, nextValue) {
  if (!item.flags) item.flags = {};
  const prevValue = Boolean(item.flags[flag]);
  item.flags[flag] = nextValue;
  errorMsg.value = "";
  setItemBusy(item.id, true);

  try {
    await setFlag(item.id, flag, nextValue);
  } catch (err) {
    item.flags[flag] = prevValue;
    errorMsg.value = formatError(err, "更新状态失败");
  } finally {
    setItemBusy(item.id, false);
  }
}

async function onRestore(item) {
  errorMsg.value = "";
  setItemBusy(item.id, true);

  try {
    await setFlag(item.id, "deleted", false);
    items.value = items.value.filter((m) => m.id !== item.id);
    total.value = Math.max(0, total.value - 1);
    filteredTotal.value = Math.max(0, filteredTotal.value - 1);
  } catch (err) {
    errorMsg.value = formatError(err, "恢复模型失败");
  } finally {
    setItemBusy(item.id, false);
  }
}

async function onBulkDelete() {
  if (selectedIds.value.size === 0 || deleting.value) return;
  deleting.value = true;
  errorMsg.value = "";

  try {
    const ids = Array.from(selectedIds.value);
    const res = await softDelete(ids);
    const deletedSet = new Set((res?.soft_deleted || []).map(String));

    items.value = items.value.filter((m) => !deletedSet.has(String(m.id)));
    const nextSelected = new Set();
    for (const id of selectedIds.value) {
      if (!deletedSet.has(String(id))) {
        nextSelected.add(id);
      }
    }
    selectedIds.value = nextSelected;
    total.value = Math.max(0, total.value - deletedSet.size);
    filteredTotal.value = Math.max(0, filteredTotal.value - deletedSet.size);
  } catch (err) {
    errorMsg.value = formatError(err, "删除模型失败");
  } finally {
    deleting.value = false;
  }
}

onMounted(() => {
  void loadPage(1, { append: false });
});

onBeforeUnmount(() => {
  activeController?.abort();
});
</script>

<style scoped>
.models-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.models-page__stats {
  display: inline-flex;
  align-items: center;
  gap: var(--space-3);
  font-size: var(--text-xs);
  color: var(--muted);
  font-variant-numeric: tabular-nums;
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
  font-size: var(--text-sm);
}

.error-banner__text {
  flex: 1;
}

.models-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: var(--space-4);
}

.empty-state {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-10) var(--space-4);
  color: var(--muted);
}

.models-page__footer {
  display: flex;
  justify-content: center;
  padding: var(--space-2) 0 var(--space-4);
}
</style>
