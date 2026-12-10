<template>
  <div class="refresh-page">
    <PageToolbar title="源端刷新">
      <button
        type="button"
        class="btn btn--primary"
        data-test="run-now"
        :disabled="runningBatch || loading"
        @click="onRunNow"
      >
        {{ runningBatch ? "入队中..." : "立即刷新一批" }}
      </button>
    </PageToolbar>

    <p v-if="actionError" class="form-error" data-test="action-error">{{ actionError }}</p>
    <p v-else-if="loadError" class="form-error">{{ loadError }}</p>

    <section class="refresh-stats" aria-label="刷新任务统计">
      <div class="surface refresh-stat" data-test="count-queued">
        <span class="refresh-stat__label">排队</span>
        <strong class="refresh-stat__value">{{ counts.queued ?? 0 }}</strong>
      </div>
      <div class="surface refresh-stat" data-test="count-running">
        <span class="refresh-stat__label">运行</span>
        <strong class="refresh-stat__value">{{ counts.running ?? 0 }}</strong>
      </div>
      <div class="surface refresh-stat" data-test="count-blocked">
        <span class="refresh-stat__label">阻塞</span>
        <strong class="refresh-stat__value">{{ counts.blocked ?? 0 }}</strong>
      </div>
      <div class="surface refresh-stat" data-test="count-failed-24h">
        <span class="refresh-stat__label">24h 失败</span>
        <strong class="refresh-stat__value">{{ counts.failed_24h ?? 0 }}</strong>
      </div>
      <div class="surface refresh-stat" data-test="count-deleted-total">
        <span class="refresh-stat__label">源端已删除</span>
        <strong class="refresh-stat__value">{{ counts.deleted_total ?? 0 }}</strong>
      </div>
    </section>

    <section class="surface refresh-config">
      <div class="refresh-config__header">
        <div>
          <h2 class="refresh-section-title">刷新配置</h2>
          <p class="form-hint">
            按计划增量同步远端模型的评论、附件与打印配置；新发现的打印配置会进入 3MF 下载队列。
          </p>
        </div>
        <div class="refresh-config__next">
          <span class="form-hint">下次运行</span>
          <strong>{{ formatTime(nextRunAt) || "未计划" }}</strong>
        </div>
      </div>

      <div class="refresh-config__grid">
        <label class="refresh-field">
          <span class="refresh-field__label">启用定时刷新</span>
          <label class="refresh-toggle">
            <input
              v-model="form.enabled"
              type="checkbox"
              data-test="enabled"
              :disabled="saving"
            />
            <span>{{ form.enabled ? "启用中" : "已停用" }}</span>
          </label>
        </label>

        <div class="refresh-field">
          <span class="refresh-field__label">定时 Cron</span>
          <CronField v-model="form.cron" placeholder="0 0 * * *" />
        </div>

        <label class="refresh-field">
          <span class="refresh-field__label">单批数量（1–5000）</span>
          <input
            v-model.number="form.batch_size"
            type="number"
            min="1"
            max="5000"
            data-test="batch-size"
            :disabled="saving"
          />
        </label>
      </div>

      <div class="refresh-config__footer">
        <button
          type="button"
          class="btn btn--primary"
          data-test="save-config"
          :disabled="saving || loading"
          @click="onSaveConfig"
        >
          {{ saving ? "保存中..." : "保存配置" }}
        </button>
        <span v-if="statusText" class="form-hint" role="status">{{ statusText }}</span>
      </div>
    </section>

    <section class="surface refresh-recent">
      <div class="refresh-recent__header">
        <h2 class="refresh-section-title">最近刷新任务</h2>
        <span class="form-hint">共 {{ recent.length }} 条</span>
      </div>

      <table v-if="recent.length" class="table refresh-table">
        <thead>
          <tr>
            <th>模型</th>
            <th>站点</th>
            <th>状态</th>
            <th>结果 / 错误</th>
            <th>更新时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in recent" :key="row.job_id">
            <td>
              <RouterLink
                v-if="row.model_id"
                :to="`/models/${row.model_id}`"
                class="refresh-table__link"
              >
                {{ row.title || `模型 #${row.model_id}` }}
              </RouterLink>
              <span v-else>{{ row.title || "—" }}</span>
            </td>
            <td>{{ siteLabel(row.site) }}</td>
            <td>
              <JobStateBadge :state="row.state" />
            </td>
            <td>
              <JobErrorReason v-if="row.last_error_code" :code="row.last_error_code" />
              <span v-else>{{ formatResult(row.result) }}</span>
            </td>
            <td class="refresh-table__time">{{ formatTime(row.updated_at) || "—" }}</td>
          </tr>
        </tbody>
      </table>

      <div v-else class="refresh-empty">
        <p class="form-hint">暂无源端刷新记录。</p>
      </div>
    </section>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted, reactive, ref } from "vue";
import { RouterLink } from "vue-router";
import PageToolbar from "../components/PageToolbar.vue";
import CronField from "../components/CronField.vue";
import JobStateBadge from "../components/jobs/JobStateBadge.vue";
import JobErrorReason from "../components/jobs/JobErrorReason.vue";
import {
  getRefreshOverview,
  runRefresh,
  saveRefreshConfig,
} from "../api/refresh.js";
import { subscribeEvents } from "../stores/events.js";
import { formatDateTime } from "../utils/time.js";

const RELOAD_DEBOUNCE_MS = 600;

const loading = ref(false);
const saving = ref(false);
const runningBatch = ref(false);
const loadError = ref("");
const actionError = ref("");
const statusText = ref("");
const nextRunAt = ref(null);
const recent = ref([]);
const counts = ref({
  queued: 0,
  running: 0,
  blocked: 0,
  failed_24h: 0,
  deleted_total: 0,
});

const form = reactive({
  enabled: true,
  cron: "0 0 * * *",
  batch_size: 200,
});

let unsubscribe = null;
let reloadTimer = null;

function formatTime(iso) {
  const formatted = formatDateTime(iso);
  return formatted ? formatted.replaceAll("/", "-") : "";
}

const SITE_LABELS = {
  cn: "国内站",
  global: "国际站",
};

function siteLabel(site) {
  return SITE_LABELS[site] || site || "—";
}

function formatResult(result) {
  if (!result || !result.status) {
    return "—";
  }
  if (result.status === "updated") {
    return `已更新（+${result.new_comments ?? 0} 评论 / +${result.new_attachments ?? 0} 附件 / +${result.new_instances ?? 0} 实例）`;
  }
  if (result.status === "source_deleted") {
    return "源端已删除";
  }
  if (result.status === "not_found_unconfirmed") {
    return "源端返回 404，未确认，下轮重查";
  }
  return String(result.status);
}

function applyOverview(data) {
  if (data?.config) {
    form.enabled = Boolean(data.config.enabled);
    form.cron = data.config.cron || "0 0 * * *";
    form.batch_size = Number(data.config.batch_size) || 200;
  }
  nextRunAt.value = data?.next_run_at ?? null;
  if (data?.counts) {
    counts.value = data.counts;
  }
  recent.value = Array.isArray(data?.recent) ? data.recent : [];
}

async function fetchOverview() {
  loading.value = true;
  loadError.value = "";
  try {
    const data = await getRefreshOverview();
    applyOverview(data);
  } catch (err) {
    loadError.value = err?.message || "加载源端刷新状态失败";
  } finally {
    loading.value = false;
  }
}

async function onSaveConfig() {
  if (saving.value) return;
  saving.value = true;
  actionError.value = "";
  statusText.value = "";
  try {
    const payload = {
      enabled: Boolean(form.enabled),
      cron: String(form.cron || "").trim(),
      batch_size: Number(form.batch_size),
    };
    const res = await saveRefreshConfig(payload);
    if (res?.config) {
      form.enabled = Boolean(res.config.enabled);
      form.cron = res.config.cron;
      form.batch_size = Number(res.config.batch_size);
    }
    nextRunAt.value = res?.next_run_at ?? null;
    statusText.value = "配置已保存";
  } catch (err) {
    actionError.value = err?.message || "保存配置失败";
  } finally {
    saving.value = false;
  }
}

async function onRunNow() {
  if (runningBatch.value) return;
  runningBatch.value = true;
  actionError.value = "";
  statusText.value = "";
  try {
    const res = await runRefresh();
    const enqueued = res?.enqueued ?? 0;
    statusText.value = `已入队 ${enqueued} 个刷新任务`;
    scheduleReload();
  } catch (err) {
    actionError.value = err?.message || "触发刷新失败";
  } finally {
    runningBatch.value = false;
  }
}

function scheduleReload() {
  if (reloadTimer) {
    clearTimeout(reloadTimer);
  }
  reloadTimer = setTimeout(() => {
    reloadTimer = null;
    void fetchOverview();
  }, RELOAD_DEBOUNCE_MS);
}

onMounted(() => {
  void fetchOverview();
  unsubscribe = subscribeEvents(["refresh", "job."], () => {
    scheduleReload();
  });
});

onUnmounted(() => {
  if (unsubscribe) {
    unsubscribe();
    unsubscribe = null;
  }
  if (reloadTimer) {
    clearTimeout(reloadTimer);
    reloadTimer = null;
  }
});
</script>

<style scoped>
.refresh-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.refresh-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: var(--space-3);
}

.refresh-stat {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding: var(--space-3) var(--space-4);
}

.refresh-stat__label {
  font-size: var(--text-xs);
  color: var(--muted);
}

.refresh-stat__value {
  font-size: var(--text-xl);
  font-weight: 700;
}

.refresh-config,
.refresh-recent {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-4);
}

.refresh-config__header,
.refresh-recent__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.refresh-section-title {
  margin: 0;
  font-size: var(--text-base);
}

.refresh-config__next {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
}

.refresh-config__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-4);
  align-items: start;
}

.refresh-field {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.refresh-field__label {
  font-size: var(--text-sm);
  font-weight: 500;
}

.refresh-toggle {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  min-height: 36px;
}

.refresh-config__footer {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}

.refresh-table__link {
  color: var(--brand);
  text-decoration: none;
  font-weight: 500;
}

.refresh-table__link:hover {
  text-decoration: underline;
}

.refresh-table__time {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  color: var(--muted);
}

.refresh-empty {
  padding: var(--space-4) 0;
  text-align: center;
}
</style>
