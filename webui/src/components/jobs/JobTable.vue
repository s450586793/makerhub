<template>
  <div class="job-table-wrap">
    <div v-if="!jobs.length" class="job-table__empty">暂无任务</div>
    <table v-else class="table job-table">
      <thead>
        <tr>
          <th>ID</th>
          <th>类型</th>
          <th>站点</th>
          <th>目标</th>
          <th>状态</th>
          <th>进度</th>
          <th>尝试</th>
          <th>更新时间</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="job in jobs"
          :key="job.id"
          class="job-table__row"
          @click="$emit('select', job.id)"
        >
          <td class="job-table__id">{{ job.id }}</td>
          <td class="job-table__kind">{{ KIND_LABELS[job.kind] || job.kind }}</td>
          <td class="job-table__site">{{ job.site_label || job.site || '—' }}</td>
          <td class="job-table__target-cell">
            <div class="job-table__target">{{ targetSummary(job.target) }}</div>
            <JobErrorReason
              v-if="job.state === 'failed' || job.state === 'blocked'"
              :code="job.last_error_code || ''"
              :error="job.last_error"
            />
          </td>
          <td>
            <JobStateBadge
              :state="job.state"
              :blocked-by="job.blocked_by || ''"
              :site-label="job.site_label || ''"
            />
          </td>
          <td class="job-table__progress">{{ formatProgress(job) }}</td>
          <td class="job-table__attempts">{{ job.attempts ?? 0 }}/{{ job.max_attempts ?? 0 }}</td>
          <td class="job-table__time">{{ formatDateTime(job.updated_at) }}</td>
          <td class="job-table__actions">
            <button
              v-if="canCancel(job.state)"
              type="button"
              class="btn job-table__btn"
              :data-test="`cancel-${job.id}`"
              :disabled="isBusy(job.id)"
              @click.stop="$emit('cancel', job.id)"
            >
              取消
            </button>
            <button
              v-else-if="canRetry(job.state)"
              type="button"
              class="btn job-table__btn"
              :data-test="`retry-${job.id}`"
              :disabled="isBusy(job.id)"
              @click.stop="$emit('retry', job.id)"
            >
              重试
            </button>
            <span v-else class="job-table__noop">—</span>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import JobStateBadge from './JobStateBadge.vue'
import JobErrorReason from './JobErrorReason.vue'
import { KIND_LABELS, formatDateTime, targetSummary } from './format.js'

const props = defineProps({
  jobs: {
    type: Array,
    required: true,
  },
  busyIds: {
    type: Array,
    default: () => [],
  },
})

defineEmits(['select', 'cancel', 'retry'])

function canCancel(state) {
  return state === 'queued' || state === 'running' || state === 'blocked'
}

function canRetry(state) {
  return state === 'failed' || state === 'cancelled'
}

function isBusy(id) {
  return props.busyIds.includes(id)
}

function formatProgress(job) {
  if (job.state !== 'running') {
    return '—'
  }
  const pct = Math.round(job.progress_percent ?? 0)
  return job.progress_message ? `${pct}% ${job.progress_message}` : `${pct}%`
}
</script>

<style scoped>
.job-table-wrap {
  width: 100%;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
}

.job-table__empty {
  padding: var(--space-8) var(--space-4);
  text-align: center;
  color: var(--muted);
  font-size: var(--text-sm);
}

.job-table__row {
  cursor: pointer;
}

.job-table__row:hover {
  background: var(--surface-soft);
}

.job-table__id,
.job-table__attempts,
.job-table__time {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  font-size: var(--text-xs);
  color: var(--muted);
}

.job-table__kind,
.job-table__site,
.job-table__progress {
  white-space: nowrap;
  font-size: var(--text-xs);
}

.job-table__target-cell {
  min-width: 200px;
  max-width: 360px;
}

.job-table__target {
  word-break: break-word;
}

.job-table__actions {
  white-space: nowrap;
}

.job-table__btn {
  min-height: 28px;
  padding: 0 var(--space-3);
  font-size: var(--text-xs);
}

.job-table__noop {
  color: var(--muted);
}
</style>
