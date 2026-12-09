import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('../api/jobs.js', () => ({ listJobs: vi.fn(), getJobCounts: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), retryJob: vi.fn() }))
vi.mock('../api/archive.js', () => ({
  submitArchive: vi.fn(),
  listMissing3mf: vi.fn(),
  retryMissing3mf: vi.fn(),
  retryAllMissing3mf: vi.fn(),
  cancelMissing3mf: vi.fn(),
  getThreeMfQuota: vi.fn(),
}))
vi.mock('../stores/events.js', () => ({ subscribeEvents: vi.fn() }))
vi.mock('../stores/attention.js', () => ({ useAttention: vi.fn() }))
import * as api from '../api/jobs.js'
import * as archiveApi from '../api/archive.js'
import { subscribeEvents } from '../stores/events.js'
import { useAttention } from '../stores/attention.js'
import TasksPage from './TasksPage.vue'

const counts = { queued: 1, running: 0, succeeded: 0, failed: 1, blocked: 0, cancelled: 0 }
const job = (o) => ({ id: 1, kind: 'archive_model', site: 'cn', site_label: '国内站', target: {}, state: 'queued',
  attempts: 0, max_attempts: 5, updated_at: '2026-12-10T00:00:00Z', ...o })
let onEvent; const unsubscribe = vi.fn()

beforeEach(() => {
  vi.useFakeTimers(); vi.clearAllMocks()
  api.listJobs.mockResolvedValue({ items: [job({ id: 2, state: 'failed', last_error_code: 'not_found' }), job({ id: 1 })], counts, next_before_id: null })
  api.getJobCounts.mockResolvedValue({ counts: { ...counts, queued: 2 } })
  archiveApi.listMissing3mf.mockResolvedValue({ total: 0, items: [] })
  archiveApi.getThreeMfQuota.mockResolvedValue({ items: [] })
  useAttention.mockReturnValue({ items: ref([]), error: ref(''), refresh: vi.fn() })
  subscribeEvents.mockImplementation((p, fn) => { onEvent = fn; return unsubscribe })
})
afterEach(() => vi.useRealTimers())

describe('TasksPage', () => {
  it('加载列表与计数并订阅 job 事件', async () => {
    const w = mount(TasksPage); await flushPromises()
    expect(api.listJobs).toHaveBeenCalledWith({ limit: 50 })
    expect(w.find('[data-test="tab-all"]').text()).toContain('2')
    expect(w.find('[data-test="tab-failed"]').text()).toContain('1')
    expect(subscribeEvents).toHaveBeenCalledWith(['job.'], expect.any(Function))
    w.unmount(); expect(unsubscribe).toHaveBeenCalled()
  })
  it('切换页签按状态请求', async () => {
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="tab-failed"]').trigger('click'); await flushPromises()
    expect(api.listJobs).toHaveBeenLastCalledWith({ state: 'failed', limit: 50 })
  })
  it('重试成功替换行，失败显示错误代码', async () => {
    api.retryJob.mockResolvedValueOnce(job({ id: 2, state: 'queued' }))
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="retry-2"]').trigger('click'); await flushPromises()
    expect(api.retryJob).toHaveBeenCalledWith(2)
    expect(w.find('[data-test="cancel-2"]').exists()).toBe(true)
    api.cancelJob.mockRejectedValueOnce(Object.assign(new Error('状态不允许'), { code: 'job_state_conflict' }))
    await w.find('[data-test="cancel-1"]').trigger('click'); await flushPromises()
    expect(w.find('[data-test="action-error"]').text()).toContain('job_state_conflict')
  })
  it('SSE 事件合并行、插入新任务并防抖刷新计数', async () => {
    const w = mount(TasksPage); await flushPromises()
    onEvent('job.progress', { id: 1, progress_percent: 50, progress_message: '下载图片' }, '10')
    onEvent('job.updated', job({ id: 1, state: 'running', progress_percent: 50, progress_message: '下载图片' }), '11')
    onEvent('job.created', job({ id: 3 }), '12'); onEvent('job.created', job({ id: 3 }), '12')
    await flushPromises()
    expect(w.text()).toContain('50% 下载图片')
    expect(w.findAll('tbody tr')).toHaveLength(3)
    expect(api.getJobCounts).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1000); await flushPromises()
    expect(api.getJobCounts).toHaveBeenCalledTimes(1)
    expect(w.find('[data-test="tab-queued"]').text()).toContain('2')
  })
  it('失败页签中任务被重新排队后移除', async () => {
    api.listJobs.mockResolvedValue({ items: [job({ id: 2, state: 'failed' })], counts, next_before_id: null })
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="tab-failed"]').trigger('click'); await flushPromises()
    onEvent('job.updated', job({ id: 2, state: 'queued' }), '20'); await flushPromises()
    expect(w.findAll('tbody tr').length).toBe(0)
  })
  it('加载更多追加下一页', async () => {
    api.listJobs.mockResolvedValueOnce({ items: [job({ id: 5 })], counts, next_before_id: 5 })
      .mockResolvedValueOnce({ items: [job({ id: 4 })], counts, next_before_id: null })
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="load-more"]').trigger('click'); await flushPromises()
    expect(api.listJobs).toHaveBeenLastCalledWith({ limit: 50, beforeId: 5 })
    expect(w.findAll('tbody tr')).toHaveLength(2); expect(w.find('[data-test="load-more"]').exists()).toBe(false)
  })
  it('tasks page shows compact attention panel', async () => {
    const w = mount(TasksPage, {
      global: {
        stubs: {
          AttentionPanel: {
            name: 'AttentionPanel',
            props: ['compact'],
            template: "<section data-test='attention'/>",
          },
        },
      },
    })
    await flushPromises()
    const panel = w.findComponent({ name: 'AttentionPanel' })
    expect(panel.exists()).toBe(true)
    expect(panel.props('compact')).toBe(true)

    const children = Array.from(w.find('.tasks-page').element.children)
    const toolbarIdx = children.findIndex((el) => el.classList.contains('app-page-toolbar'))
    const attentionIdx = children.findIndex((el) => el.getAttribute('data-test') === 'attention')
    expect(toolbarIdx).toBeGreaterThanOrEqual(0)
    expect(attentionIdx).toBe(toolbarIdx + 1)
  })
})
