export class ApiError extends Error {
  constructor(status, code, message, detail = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

function isJsonEncodableObject(body) {
  return (
    body !== undefined &&
    body !== null &&
    typeof body === "object" &&
    !(body instanceof FormData) &&
    !(body instanceof Blob) &&
    !(body instanceof ArrayBuffer) &&
    !(body instanceof URLSearchParams)
  );
}

export async function apiRequest(
  path,
  { method = "GET", body, headers, signal, redirectOn401 = true } = {},
) {
  const reqHeaders = new Headers(headers || {});
  reqHeaders.set("Accept", "application/json");

  let payload = body;
  if (isJsonEncodableObject(body)) {
    payload = JSON.stringify(body);
    if (!reqHeaders.has("Content-Type")) {
      reqHeaders.set("Content-Type", "application/json");
    }
  }

  let response;
  try {
    response = await fetch(path, {
      method,
      headers: reqHeaders,
      body: payload,
      signal,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "network_error", "无法连接到 MakerHub 服务");
  }

  if (response.status === 204) {
    return null;
  }

  let data;
  try {
    data = await response.json();
  } catch {
    throw new ApiError(
      response.status,
      "unexpected_response",
      "接口返回了非 JSON 响应",
    );
  }

  if (!response.ok) {
    if (
      response.status === 401 &&
      redirectOn401 &&
      typeof window !== "undefined" &&
      window.location.pathname !== "/login"
    ) {
      const next = `${window.location.pathname}${window.location.search}`;
      window.location.assign(`/login?next=${encodeURIComponent(next)}`);
    }

    if (data && typeof data === "object" && data.error) {
      const {
        code = "unknown_error",
        message = "请求失败",
        detail = {},
      } = data.error;
      throw new ApiError(response.status, code, message, detail);
    }

    throw new ApiError(
      response.status,
      "http_error",
      `请求失败 (${response.status})`,
      data || {},
    );
  }

  return data;
}
