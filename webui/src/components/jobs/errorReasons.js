export const ERROR_REASONS = {
  proxy_error: {
    reason: '代理连接失败',
    action: '检查设置页中该站点的代理配置',
  },
  network_error: {
    reason: '网络请求失败',
    action: '系统会自动重试；持续失败请检查 NAS 网络',
  },
  browser_unavailable: {
    reason: 'CloakBrowser 无法连接',
    action: '检查 cloakbrowser 容器是否在运行',
  },
  auth_expired: {
    reason: '站点登录已过期',
    action: '在首页「需要你处理」中重新登录该站点',
  },
  verification_required: {
    reason: '需要完成 MakerWorld 验证',
    action: '在首页「需要你处理」完成验证后自动恢复',
  },
  cloudflare_challenge: {
    reason: '需要通过 Cloudflare 验证',
    action: '在首页「需要你处理」完成验证后自动恢复',
  },
  not_found: {
    reason: '源端模型不存在或已删除',
    action: '无需重试',
  },
  rate_limited: {
    reason: '请求过于频繁被限流',
    action: '稍后自动重试',
  },
  parse_error: {
    reason: '页面解析失败',
    action: '可能是源站改版，请在日志页导出详情反馈',
  },
  worker_lost: {
    reason: '执行进程中断',
    action: '已超过最大尝试次数，可手动重试',
  },
  internal_error: {
    reason: '内部错误',
    action: '在日志页查看详情',
  },
}

export function describeError(code, error = null) {
  if (!code) {
    return null
  }
  if (code === 'rate_limited') {
    const retryAfter = error?.detail?.retry_after_s
    return {
      reason: ERROR_REASONS.rate_limited.reason,
      action:
        retryAfter != null && retryAfter !== ''
          ? `约 ${retryAfter} 秒后自动重试`
          : '稍后自动重试',
    }
  }
  if (ERROR_REASONS[code]) {
    return { ...ERROR_REASONS[code] }
  }
  return {
    reason: `错误代码 ${code}`,
    action: '在日志页查看详情',
  }
}
