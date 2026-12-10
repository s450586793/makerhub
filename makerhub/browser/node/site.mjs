const ALLOWED_FETCH_HEADERS = new Set([
  "accept",
  "accept-language",
  "authorization",
  "origin",
  "referer",
  "token",
  "x-access-token",
  "x-app-name",
  "x-app-version",
  "x-bbl-app-source",
  "x-bbl-client-type",
  "x-bbl-client-name",
  "x-bbl-client-version",
  "x-bbl-captcha-result",
  "x-token",
]);

const SAFE_RESPONSE_HEADERS = ["content-type", "retry-after", "location", "cf-mitigated"];

export function hostnameMatchesDomains(hostname, domains) {
  const cleanHostname = String(hostname || "").trim().toLowerCase().replace(/^\.+/, "");
  if (!cleanHostname || !Array.isArray(domains)) return false;
  return domains.some((domain) => {
    const cleanDomain = String(domain || "").trim().toLowerCase().replace(/^\.+/, "");
    return Boolean(cleanDomain) && (
      cleanHostname === cleanDomain || cleanHostname.endsWith(`.${cleanDomain}`)
    );
  });
}

export function isAllowedUrl(value, site) {
  const domains = Array.isArray(site?.allowed_domains) ? site.allowed_domains : [];
  try {
    const parsed = new URL(String(value || ""));
    return parsed.protocol === "https:"
      && !parsed.username
      && !parsed.password
      && (!parsed.port || parsed.port === "443")
      && hostnameMatchesDomains(parsed.hostname, domains);
  } catch {
    return false;
  }
}

export function cleanFetchHeaders(headers) {
  const source = headers && typeof headers === "object" ? headers : {};
  const result = {};
  for (const [name, value] of Object.entries(source)) {
    const cleanName = String(name || "").trim();
    if (!cleanName || !ALLOWED_FETCH_HEADERS.has(cleanName.toLowerCase()) || value == null) continue;
    result[cleanName.toLowerCase()] = String(value);
  }
  return result;
}

function headerExists(headers, targetName) {
  const normalizedTarget = String(targetName || "").toLowerCase();
  return Object.keys(headers).some((name) => name.toLowerCase() === normalizedTarget);
}

function isAuthTokenCookie(cookie) {
  return ["token", "access_token", "accesstoken"].includes(
    String(cookie?.name || "").trim().toLowerCase(),
  );
}

export function browserAuthTokenForUrl(cookies, targetUrl) {
  let hostname = "";
  try {
    hostname = new URL(String(targetUrl || "")).hostname;
  } catch {
    return "";
  }
  const match = (Array.isArray(cookies) ? cookies : []).find((cookie) => (
    isAuthTokenCookie(cookie)
    && String(cookie?.value || "").trim()
    && hostnameMatchesDomains(hostname, [cookie?.domain])
  ));
  return String(match?.value || "").trim();
}

export function isControlApiUrl(value) {
  try {
    const parsed = new URL(String(value || ""));
    return parsed.hostname.toLowerCase().startsWith("api.bambulab.")
      || parsed.pathname.startsWith("/api/")
      || parsed.pathname.startsWith("/v1/");
  } catch {
    return false;
  }
}

export function headersWithBrowserAuth(headers, cookies, targetUrl) {
  const result = { ...(headers && typeof headers === "object" ? headers : {}) };
  if (!isControlApiUrl(targetUrl)) return result;
  const token = browserAuthTokenForUrl(cookies, targetUrl);
  if (!token) return result;
  if (!headerExists(result, "authorization")) result.authorization = `Bearer ${token}`;
  if (!headerExists(result, "token")) result.token = token;
  if (!headerExists(result, "x-token")) result["x-token"] = token;
  if (!headerExists(result, "x-access-token")) result["x-access-token"] = token;
  return result;
}

export function headerValue(headers, name) {
  const target = String(name || "").toLowerCase();
  const entry = Object.entries(headers || {}).find(([key]) => key.toLowerCase() === target);
  return entry ? String(entry[1]) : "";
}

export function safeResponseHeaders(headers) {
  return Object.fromEntries(
    SAFE_RESPONSE_HEADERS
      .map((name) => [name, headerValue(headers, name)])
      .filter(([, value]) => value),
  );
}

export function isCloudflareResponse(response) {
  const headers = response?.headers || {};
  const text = String(response?.text || "").toLowerCase();
  const html = /(?:text\/html|application\/xhtml)/i.test(response?.content_type || "")
    || /^\s*(?:<!doctype\s+html|<html|<title)/i.test(text);
  if (!html) return false;
  if (headerValue(headers, "cf-mitigated").toLowerCase() === "challenge") return true;
  return [200, 403, 503].includes(Number(response?.status_code)) && (
    /(?:cf-chl-|\/cdn-cgi\/challenge-platform\/)/i.test(text)
    || /<title>\s*(?:just a moment|请稍候)/i.test(text)
  );
}

export function cleanCookie(item) {
  if (!item || typeof item !== "object") return null;
  const name = String(item.name || "").trim();
  const value = String(item.value ?? "");
  if (!name || value === "") return null;
  const cookie = {
    name,
    value,
    path: String(item.path || "/") || "/",
    secure: item.secure !== false,
  };
  if (item.domain) cookie.domain = String(item.domain);
  else if (item.url) cookie.url = String(item.url);
  else return null;
  if (typeof item.httpOnly === "boolean") cookie.httpOnly = item.httpOnly;
  if (typeof item.expires === "number" && Number.isFinite(item.expires)) cookie.expires = item.expires;
  if (["Strict", "Lax", "None"].includes(item.sameSite)) cookie.sameSite = item.sameSite;
  return cookie;
}
