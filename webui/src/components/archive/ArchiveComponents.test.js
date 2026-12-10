import { mount, flushPromises } from '@vue/test-utils'
import { vi, test, expect, beforeEach } from 'vitest'

vi.mock('../../api/archive.js', () => ({
  submitArchive: vi.fn(),
  listMissing3mf: vi.fn(),
  retryMissing3mf: vi.fn(),
  retryAllMissing3mf: vi.fn(),
  cancelMissing3mf: vi.fn(),
  getThreeMfQuota: vi.fn(),
}))

import * as api from '../../api/archive.js'
import ArchiveSubmitForm from './ArchiveSubmitForm.vue'
import MissingThreeMfPanel from './MissingThreeMfPanel.vue'

beforeEach(() => {
  vi.clearAllMocks()
})

test('submit form disables on blank and emits result', async () => {
  api.submitArchive.mockResolvedValue({ accepted: true, task_id: 7, message: '归档任务已加入队列。' })
  const w = mount(ArchiveSubmitForm)
  expect(w.find('button').attributes('disabled')).toBeDefined()
  await w.find('input').setValue('https://makerworld.com.cn/zh/models/1')
  await w.find('form').trigger('submit')
  await flushPromises()
  expect(api.submitArchive).toHaveBeenCalledWith('https://makerworld.com.cn/zh/models/1')
  expect(w.emitted('submitted')[0][0].task_id).toBe(7)
  expect(w.find('input').element.value).toBe('')
})

test('submit form shows rejection code', async () => {
  api.submitArchive.mockResolvedValue({ accepted: false, code: 'unsupported_site', message: '不支持的站点' })
  const w = mount(ArchiveSubmitForm)
  await w.find('input').setValue('https://x.test')
  await w.find('form').trigger('submit')
  await flushPromises()
  expect(w.find('[data-code="unsupported_site"]').text()).toContain('不支持的站点')
})

test('missing panel lists rows, quota and retries', async () => {
  api.listMissing3mf.mockResolvedValue({
    total: 1,
    items: [
      {
        file_id: 3,
        model_title: 'Demo',
        instance_title: 'P1',
        site: 'cn',
        state: 'verification_required',
        last_error_code: 'verification_required',
        job_state: 'blocked',
      },
    ],
  })
  api.getThreeMfQuota.mockResolvedValue({
    items: [
      { site: 'cn', used: 3, limit: 100 },
      { site: 'global', used: 0, limit: 0 },
    ],
  })
  api.retryMissing3mf.mockResolvedValue({ job_id: 9 })
  const w = mount(MissingThreeMfPanel)
  await flushPromises()
  expect(w.text()).toContain('需要验证')
  expect(w.text()).toContain('今日 3/100')
  expect(w.text()).toContain('不限')
  await w.find('[data-action="retry"]').trigger('click')
  await flushPromises()
  expect(api.retryMissing3mf).toHaveBeenCalledWith(3)
  expect(api.listMissing3mf).toHaveBeenCalledTimes(2)
  expect(w.find('[data-action="cancel"]').exists()).toBe(true)
})

test('missing panel cancels active job, hides cancel on terminal state, retries all and reloads on prop change', async () => {
  api.listMissing3mf.mockResolvedValue({
    total: 2,
    items: [
      {
        file_id: 10,
        model_title: 'Active',
        instance_title: 'P1',
        site: 'cn',
        state: 'missing',
        last_error_code: 'download_failed',
        job_state: 'queued',
      },
      {
        file_id: 11,
        model_title: 'Done',
        instance_title: 'P2',
        site: 'global',
        state: 'missing',
        last_error_code: '',
        job_state: 'failed',
      },
    ],
  })
  api.getThreeMfQuota.mockResolvedValue({ items: [] })
  api.cancelMissing3mf.mockResolvedValue({ ok: true })
  api.retryAllMissing3mf.mockResolvedValue({ count: 2 })

  const w = mount(MissingThreeMfPanel, { props: { site: 'cn', refreshKey: 0 } })
  await flushPromises()

  expect(api.listMissing3mf).toHaveBeenCalledWith({ site: 'cn' })
  expect(w.text()).toContain('缺失')
  const cancelButtons = w.findAll('[data-action="cancel"]')
  expect(cancelButtons).toHaveLength(1)

  await cancelButtons[0].trigger('click')
  await flushPromises()
  expect(api.cancelMissing3mf).toHaveBeenCalledWith(10)

  await w.find('[data-action="retry-all"]').trigger('click')
  await flushPromises()
  expect(api.retryAllMissing3mf).toHaveBeenCalledWith('cn')

  await w.setProps({ refreshKey: 1 })
  await flushPromises()
  expect(api.listMissing3mf).toHaveBeenCalledTimes(4)
})
