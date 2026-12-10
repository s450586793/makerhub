<template>
  <section class="missing-3mf surface">
    <header class="missing-3mf__header">
      <div class="missing-3mf__title-group">
        <h2 class="missing-3mf__title">缺失 3MF 文件</h2>
        <span class="missing-3mf__count">{{ total }}</span>
      </div>

      <div class="missing-3mf__header-right">
        <div v-if="quotas.length" class="missing-3mf__quotas">
          <span
            v-for="q in quotas"
            :key="q.site"
            class="missing-3mf__quota"
          >
            {{ siteLabel(q.site) }} 今日 {{ q.used }}/{{ q.limit <= 0 ? '不限' : q.limit }}
          </span>
        </div>
        <button
          type="button"
          class="btn missing-3mf__retry-all"
          data-action="retry-all"
          :disabled="retryingAll || !items.length"
          @click="onRetryAll"
        >
          {{ retryingAll ? '重试中...' : '全部重试' }}
        </button>
      </div>
    </header>

    <p v-if="errorMsg" class="missing-3mf__error">{{ errorMsg }}</p>

    <div v-if="!items.length && !loading" class="missing-3mf__empty">
      暂无缺失 3MF 文件
    </div>

    <div v-else class="missing-3mf__table-wrap">
      <table class="table missing-3mf__table">
        <thead>
          <tr>
            <th>模型</th>
            <th>配置</th>
            <th>站点</th>
            <th>状态</th>
            <th>原因</th>
            <th>任务状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.file_id">
            <td class="missing-3mf__model">{{ item.model_title || '—' }}</td>
            <td class="missing-3mf__instance">{{ item.instance_title || '—' }}</td>
            <td>{{ siteLabel(item.site) }}</td>
            <td>
              <span class="missing-3mf__state" :data-state="item.state">
                {{ stateLabel(item.state) }}
              </span>
            </td>
            <td class="missing-3mf__code">{{ item.last_error_code || '—' }}</td>
            <td>{{ jobStateLabel(item.job_state) }}</td>
            <td class="missing-3mf__actions">
              <button
                type="button"
                class="btn missing-3mf__btn"
                data-action="retry"
                :disabled="isBusy(item.file_id)"
                @click="onRetry(item.file_id)"
              >
                重试
              </button>
              <button
                v-if="canCancel(item.job_state)"
                type="button"
                class="btn missing-3mf__btn"
                data-action="cancel"
                :disabled="isBusy(item.file_id)"
                @click="onCancel(item.file_id)"
              >
                取消
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import {
  cancelMissing3mf,
  getThreeMfQuota,
  listMissing3mf,
  retryAllMissing3mf,
  retryMissing3mf,
} from '../../api/archive.js'
import { STATE_LABELS } from '../jobs/format.js'

const SITE_LABELS = {
  cn: '国内站',
  global: '国际站',
}

const FILE_STATE_LABELS = {
  missing: '缺失',
  verification_required: '需要验证',
}

const CANCELABLE_JOB_STATES = new Set(['queued', 'blocked', 'running'])

const props = defineProps({
  site: {
    type: String,
    default: null,
  },
  refreshKey: {
    type: Number,
    default: 0,
  },
})

const items = ref([])
const total = ref(0)
const quotas = ref([])
const loading = ref(false)
const retryingAll = ref(false)
const busyIds = ref([])
const errorMsg = ref('')

let loadSeq = 0

function siteLabel(site) {
  return SITE_LABELS[site] || site || '—'
}

function stateLabel(state) {
  return FILE_STATE_LABELS[state] || state || '—'
}

function jobStateLabel(jobState) {
  return STATE_LABELS[jobState] || jobState || '—'
}

function canCancel(jobState) {
  return CANCELABLE_JOB_STATES.has(jobState)
}

function isBusy(fileId) {
  return busyIds.value.includes(fileId)
}

async function loadData() {
  const seq = ++loadSeq
  loading.value = true
  errorMsg.value = ''
  try {
    const [listRes, quotaRes] = await Promise.all([
      listMissing3mf({ site: props.site }),
      getThreeMfQuota(),
    ])
    if (seq !== loadSeq) return
    items.value = Array.isArray(listRes?.items) ? listRes.items : []
    total.value = listRes?.total ?? items.value.length
    quotas.value = Array.isArray(quotaRes?.items) ? quotaRes.items : []
  } catch (err) {
    if (seq !== loadSeq) return
    errorMsg.value = err?.message || '加载缺失 3MF 列表失败'
  } finally {
    if (seq === loadSeq) {
      loading.value = false
    }
  }
}

async function runItemAction(fileId, apiFn) {
  if (isBusy(fileId)) return
  busyIds.value = [...busyIds.value, fileId]
  errorMsg.value = ''
  try {
    await apiFn(fileId)
    await loadData()
  } catch (err) {
    errorMsg.value = err?.message || '操作失败'
  } finally {
    busyIds.value = busyIds.value.filter((id) => id !== fileId)
  }
}

function onRetry(fileId) {
  return runItemAction(fileId, retryMissing3mf)
}

function onCancel(fileId) {
  return runItemAction(fileId, cancelMissing3mf)
}

async function onRetryAll() {
  if (retryingAll.value) return
  retryingAll.value = true
  errorMsg.value = ''
  try {
    await retryAllMissing3mf(props.site)
    await loadData()
  } catch (err) {
    errorMsg.value = err?.message || '全部重试失败'
  } finally {
    retryingAll.value = false
  }
}

watch(
  [() => props.site, () => props.refreshKey],
  () => {
    void loadData()
  },
)

onMounted(() => {
  void loadData()
})
</script>

<style scoped>
.missing-3mf {
  overflow: hidden;
}

.missing-3mf__header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--border);
}

.missing-3mf__title-group {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.missing-3mf__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text);
}

.missing-3mf__count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 22px;
  height: 20px;
  padding: 0 var(--space-2);
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.missing-3mf__header-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-3);
}

.missing-3mf__quotas {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}

.missing-3mf__quota {
  padding: 2px var(--space-2);
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.missing-3mf__retry-all {
  min-height: 30px;
  padding: 0 var(--space-3);
  font-size: var(--text-xs);
}

.missing-3mf__error {
  margin: 0;
  padding: var(--space-2) var(--space-4);
  background: var(--danger-soft);
  border-bottom: 1px solid var(--border);
  color: var(--danger);
  font-size: var(--text-xs);
}

.missing-3mf__empty {
  padding: var(--space-6) var(--space-4);
  text-align: center;
  color: var(--muted);
  font-size: var(--text-sm);
}

.missing-3mf__table-wrap {
  width: 100%;
  overflow-x: auto;
}

.missing-3mf__table th,
.missing-3mf__table td {
  padding: var(--space-2) var(--space-3);
  font-size: var(--text-xs);
}

.missing-3mf__model,
.missing-3mf__instance {
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.missing-3mf__code {
  color: var(--muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.missing-3mf__state {
  display: inline-flex;
  align-items: center;
  padding: 2px var(--space-2);
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  color: var(--text);
}

.missing-3mf__state[data-state='verification_required'] {
  color: var(--color-warning);
  border-color: var(--color-warning);
}

.missing-3mf__actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  white-space: nowrap;
}

.missing-3mf__btn {
  min-height: 28px;
  padding: 0 var(--space-2);
  font-size: var(--text-xs);
}
</style>
