const PROXY_PATTERNS = [
  "net::err_proxy_",
  "err_tunnel_connection_failed",
  "err_socks_",
  "err_no_supported_proxies",
];

const CONNECT_UNAVAILABLE_PATTERNS = [
  "econnrefused",
  "enotfound",
  "ehostunreach",
  "cdp endpoint returned http 5",
  "websocketdebuggerurl",
  "socket hang up",
];

const NETWORK_PATTERNS = [
  "net::err_name_not_resolved",
  "err_connection_",
  "err_internet_disconnected",
  "err_timed_out",
  "err_address_unreachable",
  "timed out",
  "timeout",
  "econnreset",
  "econnrefused",
  "enotfound",
  "ehostunreach",
  "socket hang up",
  "target closed",
  "session closed",
];

export function sanitizeReason(message) {
  return String(message || "")
    .replace(/\?[^\s]*/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 200);
}

export class BridgeFailure extends Error {
  constructor(code, detail = {}) {
    const cleanCode = String(code || "browser_error");
    const cleanDetail = detail && typeof detail === "object" ? { ...detail } : {};
    if (cleanDetail.reason !== undefined) {
      cleanDetail.reason = sanitizeReason(cleanDetail.reason);
    }
    super(cleanDetail.reason || cleanCode);
    this.name = "BridgeFailure";
    this.code = cleanCode;
    this.detail = cleanDetail;
  }
}

export function classifyError(error, { stage = "unknown", proxyConfigured = false } = {}) {
  if (error instanceof BridgeFailure) {
    return {
      code: error.code,
      detail: {
        ...error.detail,
        stage: error.detail?.stage || stage,
        reason: sanitizeReason(error.detail?.reason || error.message || error.code),
      },
    };
  }

  const rawMessage = error instanceof Error ? error.message : String(error || "");
  const lowered = rawMessage.toLowerCase();
  const reason = sanitizeReason(rawMessage);

  if (PROXY_PATTERNS.some((pattern) => lowered.includes(pattern))) {
    return { code: "proxy_error", detail: { stage, reason } };
  }

  if (stage === "connect") {
    if (CONNECT_UNAVAILABLE_PATTERNS.some((pattern) => lowered.includes(pattern))) {
      return { code: "browser_unavailable", detail: { stage, reason } };
    }
    if (/cdp endpoint returned http 40[13]/i.test(rawMessage)) {
      const authReason = sanitizeReason(
        lowered.includes("auth_token_rejected") ? reason : `auth_token_rejected: ${reason}`,
      );
      return { code: "browser_error", detail: { stage, reason: authReason } };
    }
  }

  if (lowered.includes("page_fetch_failed")) {
    return {
      code: proxyConfigured ? "proxy_error" : "network_error",
      detail: { stage, reason },
    };
  }

  if (NETWORK_PATTERNS.some((pattern) => lowered.includes(pattern))) {
    return { code: "network_error", detail: { stage, reason } };
  }

  return { code: "browser_error", detail: { stage, reason } };
}
