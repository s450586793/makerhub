import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
vi.mock('../../api/jobs.js', () => ({ getJob: vi.fn() }))
import { getJob } from '../../api/jobs.js'
import JobDetailPanel from './JobDetailPanel.vue'

describe('JobDetailPanel', () => {
  it('加载详情、时间线并可关闭', async () => {
    getJob.mockResolvedValue({ id: 9, kind: 'download_3mf', site: 'cn', site_label: '国内站', state: 'blocked',
      blocked_by: 'cn:three_mf', target: { model_id: '123' }, last_error_code: 'verification_required', last_error: null,
      result: null, events: [{ id: 1, ts: '2026-12-10T00:00:00Z', topic: 'job.created', payload: { state: 'queued' } },
                             { id: 2, ts: '2026-12-10T00:01:00Z', topic: 'job.updated', payload: { state: 'blocked' } }] })
    const w = mount(JobDetailPanel, { props: { jobId: 9 } }); await flushPromises()
    expect(getJob).toHaveBeenCalledWith(9)
    expect(w.find('[data-test="target"]').text()).toContain('"model_id": "123"')
    expect(w.findAll('[data-test="event"]')).toHaveLength(2)
    expect(w.text()).toContain('需要完成 MakerWorld 验证')
    await w.find('[data-test="close"]').trigger('click')
    expect(w.emitted('close')).toHaveLength(1)
  })
})
