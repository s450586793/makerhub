import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  submitArchive,
  listMissing3mf,
  retryMissing3mf,
  retryAllMissing3mf,
  cancelMissing3mf,
  getThreeMfQuota,
} from './archive.js'

const ok = (body) =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    }),
  )

beforeEach(() => {
  globalThis.fetch = vi.fn(() => ok({ items: [] }))
})

describe('archive api', () => {
  it('submitArchive 发送 POST /api/archive', async () => {
    await submitArchive('https://makerworld.com.cn/zh/models/1')
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('/api/archive')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({
      url: 'https://makerworld.com.cn/zh/models/1',
    })
  })

  it('listMissing3mf 拼接筛选参数并忽略空值', async () => {
    await listMissing3mf({ site: 'cn', state: '', limit: 20, offset: 0 })
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('/api/archive/missing-3mf?site=cn&limit=20&offset=0')
    expect((init?.method || 'GET').toUpperCase()).toBe('GET')
  })

  it('retry / retryAll / cancel / quota 请求正确端点与方法', async () => {
    await retryMissing3mf(3)
    await retryAllMissing3mf('global')
    await cancelMissing3mf(4)
    await getThreeMfQuota()
    expect(
      fetch.mock.calls.map(([u, i]) => [
        u,
        (i?.method || 'GET').toUpperCase(),
        i?.body ? JSON.parse(i.body) : null,
      ]),
    ).toEqual([
      ['/api/archive/missing-3mf/3/retry', 'POST', null],
      ['/api/archive/missing-3mf/retry-all', 'POST', { site: 'global' }],
      ['/api/archive/missing-3mf/4/cancel', 'POST', null],
      ['/api/archive/three-mf-quota', 'GET', null],
    ])
  })
})
