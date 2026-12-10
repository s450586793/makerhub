<template>
  <div class="tasks-page">
    <PageToolbar title="归档任务">
      <div class="tasks-tabs" role="tablist" aria-label="任务状态筛选">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          role="tab"
          class="tasks-tab"
          :class="{ 'is-active': activeTab === tab.key }"
          :aria-selected="activeTab === tab.key"
          :data-test="`tab-${tab.key}`"
          @click="selectTab(tab.key)"
        >
          <span>{{ tab.label }}</span>
          <span class="tasks-tab__count">{{ tab.count }}</span>
        </button>
      </div>
    </PageToolbar>

    <AttentionPanel :compact="true" />

    <ArchiveSubmitForm @submitted="onArchiveSubmitted" />

    <p v-if="actionError" class="form-error" data-test="action-error">{{ actionError }}</p>
    <p v-else-if="loadError" class="form-error">{{ loadError }}</p>

    <JobTable
      :jobs="jobs"
      :busy-ids="busyIds"
      @select="selectedJobId = $event"
      @cancel="onCancel"
      @retry="onRetry"
    />

    <div v-if="nextBeforeId !== null && nextBeforeId !== undefined" class="tasks-footer">
      <button
        type="button"
        class="btn"
        data-test="load-more"
        :disabled="loadingMore"
        @click="loadMore"
      >
        {{ loadingMore ? '加载中...' : '加载更多' }}
      </button>
    </div>

    <MissingThreeMfPanel :refresh-key="missingRefreshKey" />

    <JobDetailPanel
      v-if="selectedJobId !== null"
      :job-id="selectedJobId"
      @close="selectedJobId = null"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import PageToolbar from '../components/PageToolbar.vue'
import AttentionPanel from '../components/verification/AttentionPanel.vue'
import ArchiveSubmitForm from '../components/archive/ArchiveSubmitForm.vue'
import MissingThreeMfPanel from '../components/archive/MissingThreeMfPanel.vue'
import JobTable from '../components/jobs/JobTable.vue'
import JobDetailPanel from '../components/jobs/JobDetailPanel.vue'
import { STATE_LABELS } from '../components/jobs/format.js'
import { cancelJob, getJobCounts, listJobs, retryJob } from '../api/jobs.js'
import { subscribeEvents } from '../stores/events.js'

const TAB_KEYS = ['all', 'running', 'queued', 'blocked', 'failed', 'succeeded', 'cancelled']
const PAGE_LIMIT = 50
const COUNTS_DEBOUNCE_MS = 1000

const activeTab = ref('all')
const jobs = ref([])
const counts = ref({
  queued: 0,
  running: 0,
  blocked: 0,
  failed: 0,
  succeeded: 0,
  cancelled: 0,
})
const nextBeforeId = ref(null)
const loadingMore = ref(false)
const loadError = ref('')
const actionError = ref('')
const busyIds = ref([])
const selectedJobId = ref(null)
const missingRefreshKey = ref(0)

let unsubscribe = null
let countsTimer = null
let listSeq = 0

const tabs = computed(() => {
  const c = counts.value || {}
  const total =
    (c.queued ?? 0) +
    (c.running ?? 0) +
    (c.blocked ?? 0) +
    (c.failed ?? 0) +
    (c.succeeded ?? 0) +
    (c.cancelled ?? 0)
  return TAB_KEYS.map((key) => ({
    key,
    label: key === 'all' ? '全部' : STATE_LABELS[key] || key,
    count: key === 'all' ? total : (c[key] ?? 0),
  }))
})

function buildListParams(beforeId) {
  const params = { limit: PAGE_LIMIT }
  if (activeTab.value !== 'all') {
    params.state = activeTab.value
  }
  if (beforeId !== undefined && beforeId !== null) {
    params.beforeId = beforeId
  }
  return params
}

async function fetchJobs() {
  const seq = ++listSeq
  loadError.value = ''
  try {
    const res = await listJobs(buildListParams())
    if (seq !== listSeq) return
    jobs.value = Array.isArray(res?.items) ? res.items : []
    if (res?.counts) {
      counts.value = res.counts
    }
    nextBeforeId.value = res?.next_before_id ?? null
  } catch (err) {
    if (seq !== listSeq) return
    loadError.value = err?.code ? `${err.code}：${err.message}` : err?.message || '加载任务失败'
  }
}

async function selectTab(key) {
  activeTab.value = key
  await fetchJobs()
}

async function loadMore() {
  if (nextBeforeId.value === null || nextBeforeId.value === undefined || loadingMore.value) {
    return
  }
  loadingMore.value = true
  loadError.value = ''
  try {
    const res = await listJobs(buildListParams(nextBeforeId.value))
    const nextItems = Array.isArray(res?.items) ? res.items : []
    const existingIds = new Set(jobs.value.map((item) => item.id))
    jobs.value = [...jobs.value, ...nextItems.filter((item) => !existingIds.has(item.id))]
    if (res?.counts) {
      counts.value = res.counts
    }
    nextBeforeId.value = res?.next_before_id ?? null
  } catch (err) {
    loadError.value = err?.code ? `${err.code}：${err.message}` : err?.message || '加载更多失败'
  } finally {
    loadingMore.value = false
  }
}

function replaceOrRemoveJob(updated) {
  if (!updated || updated.id === undefined) return
  const matchesTab = activeTab.value === 'all' || updated.state === activeTab.value
  if (!matchesTab) {
    jobs.value = jobs.value.filter((item) => item.id !== updated.id)
    return
  }
  const idx = jobs.value.findIndex((item) => item.id === updated.id)
  if (idx !== -1) {
    const next = [...jobs.value]
    next[idx] = { ...next[idx], ...updated }
    jobs.value = next
  }
}

async function runJobAction(id, apiFn) {
  if (busyIds.value.includes(id)) return
  busyIds.value = [...busyIds.value, id]
  actionError.value = ''
  try {
    const updated = await apiFn(id)
    replaceOrRemoveJob(updated)
  } catch (err) {
    actionError.value = err?.code ? `${err.code}：${err.message}` : err?.message || '操作失败'
  } finally {
    busyIds.value = busyIds.value.filter((item) => item !== id)
  }
}

function onCancel(id) {
  return runJobAction(id, cancelJob)
}

function onRetry(id) {
  return runJobAction(id, retryJob)
}

function onArchiveSubmitted() {
  missingRefreshKey.value += 1
  void fetchJobs()
}

function scheduleCountsRefresh() {
  if (countsTimer !== null) {
    clearTimeout(countsTimer)
  }
  countsTimer = setTimeout(async () => {
    countsTimer = null
    try {
      const res = await getJobCounts()
      if (res?.counts) {
        counts.value = res.counts
      }
    } catch {
      // ignore background count refresh errors
    }
  }, COUNTS_DEBOUNCE_MS)
}

function onEvent(topic, data) {
  if (!data || data.id === undefined) return

  if (topic === 'job.progress' || topic === 'job.updated') {
    const idx = jobs.value.findIndex((item) => item.id === data.id)
    if (idx !== -1) {
      const merged = { ...jobs.value[idx], ...data }
      if (topic === 'job.updated' && activeTab.value !== 'all' && merged.state !== activeTab.value) {
        jobs.value = jobs.value.filter((item) => item.id !== data.id)
      } else {
        const next = [...jobs.value]
        next[idx] = merged
        jobs.value = next
      }
    }
  } else if (topic === 'job.created') {
    if (activeTab.value === 'all' || activeTab.value === 'queued') {
      if (!jobs.value.some((item) => item.id === data.id)) {
        jobs.value = [data, ...jobs.value]
      }
    }
  }

  if (topic === 'job.created' || topic === 'job.updated') {
    scheduleCountsRefresh()
  }
}

onMounted(() => {
  unsubscribe = subscribeEvents(['job.'], onEvent)
  void fetchJobs()
})

onUnmounted(() => {
  if (typeof unsubscribe === 'function') {
    unsubscribe()
    unsubscribe = null
  }
  if (countsTimer !== null) {
    clearTimeout(countsTimer)
    countsTimer = null
  }
})
</script>

<style scoped>
.tasks-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.tasks-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1);
}

.tasks-tab {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  min-height: 32px;
  padding: 0 var(--space-3);
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  font-size: var(--text-xs);
  font-weight: 500;
  cursor: pointer;
}

.tasks-tab:hover {
  background: var(--surface-soft);
  color: var(--text);
}

.tasks-tab.is-active {
  background: var(--brand-soft);
  border-color: var(--brand);
  color: var(--brand);
}

.tasks-tab__count {
  font-variant-numeric: tabular-nums;
  opacity: 0.85;
}

.tasks-footer {
  display: flex;
  justify-content: center;
  padding-top: var(--space-2);
}
</style>
