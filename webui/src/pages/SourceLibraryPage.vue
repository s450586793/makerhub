<template>
  <div class="source-library-page">
    <PageToolbar title="订阅来源">
      <div class="source-library-page__sort" role="group" aria-label="排序方式">
        <button
          type="button"
          class="btn"
          :class="{ 'btn--primary': sort === 'recent' }"
          data-test="sort-recent"
          @click="setSort('recent')"
        >
          最近同步
        </button>
        <button
          type="button"
          class="btn"
          :class="{ 'btn--primary': sort === 'models' }"
          data-test="sort-models"
          @click="setSort('models')"
        >
          模型数量
        </button>
      </div>

      <RouterLink class="btn" to="/subscriptions/manage" data-test="manage-link">
        订阅管理
      </RouterLink>
    </PageToolbar>

    <div v-if="errorMsg" class="error-banner" role="alert">
      <span class="error-banner__text">{{ errorMsg }}</span>
      <button type="button" class="btn" data-test="retry-load" @click="loadCards">
        重试
      </button>
    </div>

    <div v-if="cards.length" class="source-library-grid">
      <SourceCard
        v-for="card in cards"
        :key="card.subscription_id"
        :card="card"
        :busy="syncingIds.has(card.subscription_id)"
        @open="onOpen"
        @sync="onSync"
      />
    </div>

    <div v-else-if="loading" class="empty-state surface">
      <p>正在加载订阅来源...</p>
    </div>

    <div v-else class="empty-state surface">
      <p>暂无订阅来源，请前往「订阅管理」添加。</p>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from "vue";
import { RouterLink, useRouter } from "vue-router";
import PageToolbar from "../components/PageToolbar.vue";
import SourceCard from "../components/SourceCard.vue";
import { listSourceCards, syncSubscription } from "../api/subscriptions.js";
import { subscribeEvents } from "../stores/events.js";

const router = useRouter();
const sort = ref("recent");
const cards = ref([]);
const loading = ref(false);
const errorMsg = ref("");
const syncingIds = ref(new Set());

let unsubscribe = null;

async function loadCards() {
  loading.value = true;
  errorMsg.value = "";
  try {
    const res = await listSourceCards(sort.value);
    cards.value = Array.isArray(res?.cards) ? res.cards : [];
  } catch (err) {
    errorMsg.value = err?.message || "加载订阅来源失败";
  } finally {
    loading.value = false;
  }
}

function setSort(nextSort) {
  if (sort.value === nextSort) {
    return;
  }
  sort.value = nextSort;
  void loadCards();
}

function onOpen(subscriptionId) {
  void router.push(`/subscriptions/sources/${subscriptionId}`);
}

async function onSync(subscriptionId) {
  if (syncingIds.value.has(subscriptionId)) {
    return;
  }
  const next = new Set(syncingIds.value);
  next.add(subscriptionId);
  syncingIds.value = next;
  errorMsg.value = "";
  try {
    await syncSubscription(subscriptionId);
    await loadCards();
  } catch (err) {
    errorMsg.value = err?.message || "触发同步失败";
  } finally {
    const cleaned = new Set(syncingIds.value);
    cleaned.delete(subscriptionId);
    syncingIds.value = cleaned;
  }
}

onMounted(() => {
  void loadCards();
  unsubscribe = subscribeEvents(["subscriptions"], () => {
    void loadCards();
  });
});

onBeforeUnmount(() => {
  if (unsubscribe) {
    unsubscribe();
    unsubscribe = null;
  }
});
</script>

<style scoped>
.source-library-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.source-library-page__sort {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
}

.source-library-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: var(--space-4);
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
