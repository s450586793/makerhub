import { formatDateTime as formatShanghaiDateTime } from '../../utils/time.js'

export const KIND_LABELS = {
  archive_model: '归档模型',
  discover_batch: '批量发现',
  download_3mf: '下载 3MF',
  sync_subscription: '同步订阅',
  refresh_model: '源端刷新',
  organize_local: '本地整理',
  render_preview: '渲染封面',
}

export const STATE_LABELS = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  failed: '失败',
  blocked: '已阻塞',
  cancelled: '已取消',
}

const GATE_KIND_LABELS = {
  three_mf: '3MF',
  browse: '浏览',
}

const SITE_FALLBACK_LABELS = {
  cn: '国内站',
  global: '国际站',
}

export function formatDateTime(iso) {
  return formatShanghaiDateTime(iso) || '—'
}

export function targetSummary(target) {
  if (!target) {
    return '—'
  }
  const raw =
    typeof target === 'string'
      ? target
      : target.title || target.url || target.model_id || JSON.stringify(target)
  const text = String(raw || '')
  if (!text) {
    return '—'
  }
  return text.length > 80 ? `${text.slice(0, 79)}…` : text
}

export function blockedText(blockedBy, siteLabel = '') {
  if (!blockedBy) {
    return ''
  }
  const parts = String(blockedBy).split(':')
  if (parts.length !== 2) {
    return blockedBy
  }
  const [site, kind] = parts
  const kindLabel = GATE_KIND_LABELS[kind]
  if (!kindLabel) {
    return blockedBy
  }
  const siteText = siteLabel || SITE_FALLBACK_LABELS[site] || site
  return `等待 ${siteText} ${kindLabel} 门禁`
}
