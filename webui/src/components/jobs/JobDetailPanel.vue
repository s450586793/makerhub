<template>
  <div class="job-detail-backdrop" @click.self="$emit('close')">
    <aside class="job-detail-panel" aria-label="任务详情">
      <header class="job-detail-panel__header">
        <div class="job-detail-panel__title-group">
          <h2 class="job-detail-panel__title">任务 #{{ jobId }}</h2>
          <span v-if="job" class="job-detail-panel__meta">
            {{ KIND_LABELS[job.kind] || job.kind }} · {{ job.site_label || job.site || '—' }}
          </span>
        </div>
        <div class="job-detail-panel__header-right">
          <JobStateBadge
            v-if="job"
            :state="job.state"
            :blocked-by="job.blocked_by || ''"
            :site-label="job.site_label || ''"
          />
          <button
            type="button"
            class="btn job-detail-panel__close"
            data-test="close"
            aria-label="关闭详情"
            @click="$emit('close')"
          >
            <X :size="16" aria-hidden="true" />
            <span>关闭</span>
          </button>
        </div>
      </header>

      <div class="job-detail-panel__body">
        <p v-if="loading" class="job-detail-panel__status">正在加载任务详情...</p>
        <p v-else-if="error" class="form-error">{{ error }}</p>

        <template v-else-if="job">
          <JobErrorReason
            :code="job.last_error_code || ''"
            :error="job.last_error"
          />

          <section class="job-detail-panel__section">
            <h3 class="job-detail-panel__section-title">目标参数</h3>
            <pre class="job-detail-panel__code" data-test="target">{{ formatJson(job.target ?? {}) }}</pre>
          </section>

          <section v-if="job.result !== null && job.result !== undefined" class="job-detail-panel__section">
            <h3 class="job-detail-panel__section-title">执行结果</h3>
            <pre class="job-detail-panel__code" data-test="result">{{ formatJson(job.result) }}</pre>
          </section>

          <section class="job-detail-panel__section">
            <h3 class="job-detail-panel__section-title">事件时间线</h3>
            <p v-if="!events.length" class="job-detail-panel__empty">暂无事件记录</p>
            <ul v-else class="job-detail-panel__timeline">
              <li
                v-for="ev in events"
                :key="ev.id || `${ev.ts}-${ev.topic}`"
                class="job-detail-panel__event"
                data-test="event"
              >
                <span class="job-detail-panel__event-time">{{ formatDateTime(ev.ts) }}</span>
                <span class="job-detail-panel__event-topic">{{ ev.topic }}</span>
                <span class="job-detail-panel__event-msg">{{ eventSummary(ev) }}</span>
              </li>
            </ul>
          </section>
        </template>
      </div>
    </aside>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { X } from '@lucide/vue'
import { getJob } from '../../api/jobs.js'
import JobStateBadge from './JobStateBadge.vue'
import JobErrorReason from './JobErrorReason.vue'
import { KIND_LABELS, formatDateTime } from './format.js'

const props = defineProps({
  jobId: {
    type: Number,
    required: true,
  },
})

defineEmits(['close'])

const job = ref(null)
const loading = ref(false)
const error = ref('')
let requestSeq = 0

const events = computed(() => (Array.isArray(job.value?.events) ? job.value.events : []))

function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value ?? '')
  }
}

function eventSummary(ev) {
  const payload = ev?.payload
  if (!payload || typeof payload !== 'object') {
    return ''
  }
  return payload.state ?? payload.progress_message ?? ''
}

async function fetchDetail(id) {
  const seq = ++requestSeq
  loading.value = true
  error.value = ''
  try {
    const data = await getJob(id)
    if (seq === requestSeq) {
      job.value = data
    }
  } catch (err) {
    if (seq === requestSeq) {
      job.value = null
      error.value = err?.code ? `${err.code}：${err.message}` : err?.message || '加载任务详情失败'
    }
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

watch(
  () => props.jobId,
  (id) => {
    if (id !== null && id !== undefined) {
      void fetchDetail(id)
    }
  },
  { immediate: true },
)
</script>

<style scoped>
.job-detail-backdrop {
  position: fixed;
  inset: 0;
  z-index: 40;
  display: flex;
  justify-content: flex-end;
  background: rgba(0, 0, 0, 0.45);
}

.job-detail-panel {
  width: min(520px, 100vw);
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border-left: 1px solid var(--border);
  box-shadow: var(--shadow-2);
}

.job-detail-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-4);
  border-bottom: 1px solid var(--border);
  background: var(--surface-soft);
}

.job-detail-panel__title-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.job-detail-panel__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text);
}

.job-detail-panel__meta {
  font-size: var(--text-xs);
  color: var(--muted);
}

.job-detail-panel__header-right {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
}

.job-detail-panel__close {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  min-height: 30px;
  padding: 0 var(--space-2);
  font-size: var(--text-xs);
}

.job-detail-panel__body {
  flex: 1;
  overflow-y: auto;
  padding: var(--space-4);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.job-detail-panel__status,
.job-detail-panel__empty {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--muted);
}

.job-detail-panel__section {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.job-detail-panel__section-title {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}

.job-detail-panel__code {
  margin: 0;
  padding: var(--space-3);
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--surface-soft);
  color: var(--text);
  font-size: var(--text-xs);
  line-height: 1.5;
  overflow-x: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

.job-detail-panel__timeline {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.job-detail-panel__event {
  display: grid;
  grid-template-columns: auto auto 1fr;
  align-items: baseline;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-soft);
  font-size: var(--text-xs);
}

.job-detail-panel__event-time {
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.job-detail-panel__event-topic {
  color: var(--text);
  font-weight: 600;
  white-space: nowrap;
}

.job-detail-panel__event-msg {
  color: var(--muted);
  word-break: break-word;
}
</style>
