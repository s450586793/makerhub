<template>
  <div class="logs-page">
    <PageToolbar title="日志">
      <div class="logs__filters">
        <input
          v-model.trim="q"
          type="search"
          class="logs__filter-search"
          aria-label="搜索日志"
          placeholder="搜索消息、模块或字段..."
          @input="onKeywordInput"
          @keydown.enter.prevent="onKeywordEnter"
        />

        <select
          v-model="level"
          class="logs__filter-select"
          aria-label="日志级别"
          @change="reload"
        >
          <option value="">全部级别</option>
          <option value="info">info 及以上</option>
          <option value="warning">warning 及以上</option>
          <option value="error">error</option>
        </select>

        <select
          v-model="scope"
          class="logs__filter-select"
          aria-label="日志模块"
          @change="reload"
        >
          <option value="">全部模块</option>
          <option v-for="item in scopes" :key="item" :value="item">
            {{ item }}
          </option>
        </select>

        <select
          v-model="timeRange"
          class="logs__filter-select"
          aria-label="时间范围"
          @change="reload"
        >
          <option value="1h">最近 1 小时</option>
          <option value="24h">最近 24 小时</option>
          <option value="7d">最近 7 天</option>
          <option value="">全部时间</option>
        </select>
      </div>
    </PageToolbar>

    <p v-if="error" class="form-error">{{ error }}</p>

    <div class="logs__table-wrap">
      <table v-if="items.length" class="table">
        <thead>
          <tr>
            <th>时间</th>
            <th>级别</th>
            <th>模块</th>
            <th>消息</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in items" :key="row.id">
            <tr class="logs__row" @click="toggleExpand(row.id)">
              <td class="logs__time">{{ formatDateTime(row.ts) || "-" }}</td>
              <td>
                <span :class="['logs__level', levelClass(row.level)]">
                  {{ row.level || "-" }}
                </span>
              </td>
              <td class="logs__scope">{{ row.scope || "-" }}</td>
              <td class="logs__message">{{ row.message || "-" }}</td>
            </tr>
            <tr v-if="expandedIds.has(row.id)" class="logs__detail-row">
              <td colspan="4">
                <pre class="logs__fields">{{ formatFields(row.fields) }}</pre>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
      <div v-else-if="!loading && !error" class="empty-state">
        <p>当前条件下没有日志。</p>
      </div>
      <div v-else-if="loading && !items.length" class="empty-state">
        <p>正在加载日志...</p>
      </div>
    </div>

    <div
      v-if="nextBeforeId !== null && nextBeforeId !== undefined"
      class="logs__footer"
    >
      <button
        type="button"
        class="btn logs__more"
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
import PageToolbar from "../components/PageToolbar.vue";
import { fetchLogs } from "../api/system.js";
import { formatDateTime } from "../utils/time.js";

const RANGE_MS = {
  "1h": 60 * 60 * 1000,
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
};

const q = ref("");
const level = ref("");
const scope = ref("");
const timeRange = ref("");

const items = ref([]);
const scopes = ref([]);
const nextBeforeId = ref(null);
const expandedIds = ref(new Set());
const loading = ref(false);
const error = ref("");

let debounceTimer = null;

function buildQuery(beforeId) {
  const params = {};
  if (q.value) params.q = q.value;
  if (level.value) params.level = level.value;
  if (scope.value) params.scope = scope.value;
  const ms = RANGE_MS[timeRange.value];
  if (ms) {
    params.since = new Date(Date.now() - ms).toISOString();
  }
  if (beforeId !== undefined && beforeId !== null) {
    params.before_id = beforeId;
  }
  return params;
}

async function loadLogs({ append = false } = {}) {
  loading.value = true;
  error.value = "";
  try {
    const res = await fetchLogs(
      buildQuery(append ? nextBeforeId.value : undefined),
    );
    const rows = res?.items || [];
    items.value = append ? [...items.value, ...rows] : rows;
    nextBeforeId.value = res?.next_before_id ?? null;
    if (Array.isArray(res?.scopes)) {
      scopes.value = res.scopes;
    }
  } catch (err) {
    error.value = err?.message || "加载日志失败";
  } finally {
    loading.value = false;
  }
}

function reload() {
  expandedIds.value = new Set();
  nextBeforeId.value = null;
  return loadLogs({ append: false });
}

function loadMore() {
  if (nextBeforeId.value === null || nextBeforeId.value === undefined) return;
  return loadLogs({ append: true });
}

function onKeywordInput() {
  if (debounceTimer) clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => {
    reload();
  }, 400);
}

function onKeywordEnter() {
  if (debounceTimer) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  reload();
}

function toggleExpand(id) {
  const next = new Set(expandedIds.value);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  expandedIds.value = next;
}

function levelClass(lvl) {
  const normalized = String(lvl || "").toLowerCase();
  if (normalized === "error") return "logs__level--error";
  if (normalized === "warning" || normalized === "warn") {
    return "logs__level--warning";
  }
  return "logs__level--info";
}

function formatFields(fields) {
  return JSON.stringify(fields ?? {}, null, 2);
}

onMounted(() => {
  reload();
});

onBeforeUnmount(() => {
  if (debounceTimer) {
    clearTimeout(debounceTimer);
  }
});
</script>
