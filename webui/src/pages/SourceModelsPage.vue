<template>
  <div class="source-models-page">
    <PageToolbar :title="pageTitle">
      <div class="source-models-page__filters" role="group" aria-label="状态筛选">
        <button
          v-for="opt in STATE_OPTIONS"
          :key="opt.value"
          type="button"
          class="btn"
          :class="{ 'btn--primary': state === opt.value }"
          :data-test="`state-${opt.value}`"
          @click="setState(opt.value)"
        >
          {{ opt.label }}
        </button>
      </div>

      <RouterLink class="btn" to="/subscriptions">返回订阅库</RouterLink>
    </PageToolbar>

    <div v-if="errorMsg" class="error-banner" role="alert">
      <span class="error-banner__text">{{ errorMsg }}</span>
      <button type="button" class="btn" data-test="retry-load" @click="loadModels">
        重试
      </button>
    </div>

    <template v-if="items.length">
      <div v-if="archivedItems.length" class="models-grid">
        <ModelCard
          v-for="item in archivedItems"
          :key="`model-${item.source_model_id}`"
          :model="item.model"
        />
      </div>

      <section v-if="pendingItems.length" class="surface source-models-placeholders">
        <div
          v-for="item in pendingItems"
          :key="`pending-${item.source_model_id}`"
          class="source-models-placeholder-row"
        >
          <a
            :href="item.url"
            target="_blank"
            rel="noopener noreferrer"
            class="source-models-placeholder-row__link"
          >
            {{ item.url || item.source_model_id }}
          </a>
          <span
            class="source-models-placeholder-row__badge"
            :class="{ 'source-models-placeholder-row__badge--removed': item.removed }"
          >
            {{ item.removed ? "已从来源移除" : "等待归档" }}
          </span>
        </div>
      </section>
    </template>

    <div v-else-if="loading" class="empty-state surface">
      <p>正在加载来源模型...</p>
    </div>

    <div v-else class="empty-state surface">
      <p>当前筛选下暂无模型条目</p>
    </div>

    <div v-if="totalPages > 1" class="source-models-page__pagination">
      <button
        type="button"
        class="btn"
        data-test="prev-page"
        :disabled="page <= 1 || loading"
        @click="setPage(page - 1)"
      >
        上一页
      </button>
      <span class="source-models-page__page-info">
        第 {{ page }} / {{ totalPages }} 页（共 {{ total }} 项）
      </span>
      <button
        type="button"
        class="btn"
        data-test="next-page"
        :disabled="page >= totalPages || loading"
        @click="setPage(page + 1)"
      >
        下一页
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import PageToolbar from "../components/PageToolbar.vue";
import ModelCard from "../components/library/ModelCard.vue";
import { listSourceModels } from "../api/subscriptions.js";
import { subscribeEvents } from "../stores/events.js";

const PAGE_SIZE = 48;
const STATE_OPTIONS = [
  { value: "all", label: "全部" },
  { value: "archived", label: "已归档" },
  { value: "missing", label: "待归档" },
  { value: "removed", label: "已移除" },
];

const route = useRoute();
const state = ref("all");
const page = ref(1);
const total = ref(0);
const subscription = ref(null);
const items = ref([]);
const loading = ref(false);
const errorMsg = ref("");

let abortController = null;
let unsubscribe = null;

const sourceId = computed(() => route.params.id);
const pageTitle = computed(() => subscription.value?.name || "来源模型");
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)));

const archivedItems = computed(() =>
  items.value.filter((item) => item.archived && item.model),
);
const pendingItems = computed(() =>
  items.value.filter((item) => !(item.archived && item.model)),
);

async function loadModels() {
  if (abortController) {
    abortController.abort();
  }
  abortController = new AbortController();
  const { signal } = abortController;

  loading.value = true;
  errorMsg.value = "";
  try {
    const res = await listSourceModels(
      sourceId.value,
      { page: page.value, pageSize: PAGE_SIZE, state: state.value },
      { signal },
    );
    if (signal.aborted) {
      return;
    }
    subscription.value = res?.subscription ?? null;
    total.value = Number(res?.total ?? 0);
    items.value = Array.isArray(res?.items) ? res.items : [];
  } catch (err) {
    if (signal.aborted || err?.name === "AbortError") {
      return;
    }
    errorMsg.value = err?.message || "加载来源模型失败";
  } finally {
    if (!signal.aborted) {
      loading.value = false;
    }
  }
}

function setState(nextState) {
  if (state.value === nextState) {
    return;
  }
  state.value = nextState;
  page.value = 1;
  void loadModels();
}

function setPage(nextPage) {
  const clamped = Math.max(1, Math.min(totalPages.value, nextPage));
  if (clamped === page.value) {
    return;
  }
  page.value = clamped;
  void loadModels();
}

onMounted(() => {
  void loadModels();
  unsubscribe = subscribeEvents(["subscriptions"], () => {
    void loadModels();
  });
});

onBeforeUnmount(() => {
  if (abortController) {
    abortController.abort();
    abortController = null;
  }
  if (unsubscribe) {
    unsubscribe();
    unsubscribe = null;
  }
});
</script>

<style scoped>
.source-models-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.source-models-page__filters {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-1);
}

.models-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: var(--space-4);
}

.source-models-placeholders {
  display: flex;
  flex-direction: column;
}

.source-models-placeholder-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--border);
}

.source-models-placeholder-row:last-child {
  border-bottom: none;
}

.source-models-placeholder-row__link {
  color: var(--text);
  text-decoration: none;
  font-size: var(--text-sm);
  word-break: break-all;
}

.source-models-placeholder-row__link:hover {
  text-decoration: underline;
}

.source-models-placeholder-row__badge {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: var(--text-xs);
}

.source-models-placeholder-row__badge--removed {
  background: var(--danger-soft);
  color: var(--danger);
}

.source-models-page__pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
}

.source-models-page__page-info {
  font-size: var(--text-sm);
  color: var(--muted);
}

.empty-state {
  padding: var(--space-6);
  text-align: center;
  color: var(--muted);
}

.error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-md);
  background: var(--danger-soft);
  color: var(--danger);
}
</style>
