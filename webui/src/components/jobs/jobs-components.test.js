import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import JobStateBadge from './JobStateBadge.vue'
import JobErrorReason from './JobErrorReason.vue'
import JobTable from './JobTable.vue'
import { blockedText, formatDateTime } from './format.js'

const job = (o = {}) => ({
  id: 1,
  kind: 'archive_model',
  site: 'cn',
  site_label: '国内站',
  target: { url: 'https://x/1' },
  state: 'queued',
  attempts: 0,
  max_attempts: 5,
  blocked_by: null,
  last_error_code: null,
  last_error: null,
  progress_percent: null,
  progress_message: null,
  updated_at: '2026-12-10T00:00:00Z',
  ...o,
})

describe('format', () => {
  it('门禁 key 转中文并按上海时区展示', () => {
    expect(blockedText('cn:three_mf', '国内站')).toBe('等待 国内站 3MF 门禁')
    expect(blockedText('quota:cn:three_mf', '国内站')).toBe('quota:cn:three_mf')
    expect(formatDateTime('2026-12-10T00:00:00Z')).toContain('08:00:00')
    expect(formatDateTime(null)).toBe('—')
  })
})

describe('JobStateBadge', () => {
  it('blocked 显示门禁说明', () => {
    const w = mount(JobStateBadge, { props: { state: 'blocked', blockedBy: 'cn:three_mf', siteLabel: '国内站' } })
    expect(w.classes()).toContain('job-state--blocked')
    expect(w.text()).toContain('已阻塞')
    expect(w.text()).toContain('等待 国内站 3MF 门禁')
  })
})

describe('JobErrorReason', () => {
  it('类型化原因与建议动作', () => {
    const w = mount(JobErrorReason, { props: { code: 'proxy_error', error: { code: 'proxy_error', message: 'reset', detail: {} } } })
    expect(w.find('.job-error__reason').text()).toBe('代理连接失败')
    expect(w.find('.job-error__action').text()).toBe('检查设置页中该站点的代理配置')
  })
  it('未知 code 显示代码而非笼统文案', () => {
    const w = mount(JobErrorReason, { props: { code: 'weird_code' } })
    expect(w.text()).toContain('weird_code')
    expect(w.text()).not.toContain('服务不可用')
  })
  it('rate_limited 显示等待秒数', () => {
    const w = mount(JobErrorReason, { props: { code: 'rate_limited', error: { detail: { retry_after_s: 120 } } } })
    expect(w.text()).toContain('120')
  })
})

describe('JobTable', () => {
  it('按状态显示操作并发出事件', async () => {
    const w = mount(JobTable, { props: { jobs: [job(), job({ id: 2, state: 'failed', last_error_code: 'not_found' })], busyIds: [] } })
    await w.find('[data-test="cancel-1"]').trigger('click')
    await w.find('[data-test="retry-2"]').trigger('click')
    expect(w.emitted('cancel')).toEqual([[1]])
    expect(w.emitted('retry')).toEqual([[2]])
    expect(w.emitted('select')).toBeUndefined()
    expect(w.find('[data-test="retry-1"]').exists()).toBe(false)
    expect(w.text()).toContain('源端模型不存在或已删除')
    await w.findAll('tbody tr')[0].trigger('click')
    expect(w.emitted('select')).toEqual([[1]])
  })
  it('busy 禁用按钮、运行中显示进度、空列表提示', () => {
    const w = mount(JobTable, { props: { jobs: [job({ state: 'running', progress_percent: 42.4, progress_message: '下载图片' })], busyIds: [1] } })
    expect(w.find('[data-test="cancel-1"]').attributes('disabled')).toBeDefined()
    expect(w.text()).toContain('42% 下载图片')
    expect(mount(JobTable, { props: { jobs: [] } }).text()).toContain('暂无任务')
  })
})
