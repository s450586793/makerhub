const ERROR_COPY_MAP = {
  proxy_error: {
    reason: "代理连接失败",
    action: "检查该站点代理地址，或改为直连",
  },
  network_error: {
    reason: "网络请求失败或超时",
    action: "稍后自动重试；持续失败请检查网络",
  },
  browser_unavailable: {
    reason: "CloakBrowser 服务无法连接",
    action: "检查 cloakbrowser 容器是否运行",
  },
  browser_error: {
    reason: "浏览器操作失败",
    action: "查看日志中的详细原因",
  },
  auth_expired: {
    reason: "登录已过期",
    action: "点「在 CloakBrowser 登录」重新登录",
  },
  verification_required: {
    reason: "MakerWorld 要求完成验证",
    action: "在首页「需要你处理」完成验证",
  },
  cloudflare_challenge: {
    reason: "需要完成 Cloudflare 验证",
    action: "在 CloakBrowser 窗口中手动完成",
  },
  rate_limited: {
    reason: "MakerWorld 限流",
    action: "到期后自动恢复",
  },
  not_found: {
    reason: "目标不存在或已删除",
    action: "无需处理",
  },
  parse_error: {
    reason: "返回内容无法解析",
    action: "查看日志并反馈",
  },
  invalid_proxy: {
    reason: "代理地址格式不正确",
    action: "使用 http://、https:// 或 socks5://主机:端口",
  },
};

const FALLBACK_ERROR_COPY = {
  reason: "未知错误",
  action: "查看日志",
};

const GATE_STATE_LABELS = {
  unknown: "未检测",
  ok: "正常",
  verification_required: "需验证",
  cloudflare_challenge: "需 CF 验证",
  auth_expired: "登录过期",
  rate_limited: "限流中",
  rechecking: "复测中",
};

export function describeError(code) {
  if (!code || !ERROR_COPY_MAP[code]) {
    return { ...FALLBACK_ERROR_COPY };
  }
  return { ...ERROR_COPY_MAP[code] };
}

export function gateStateLabel(state) {
  if (!state) {
    return GATE_STATE_LABELS.unknown;
  }
  return GATE_STATE_LABELS[state] || state;
}
