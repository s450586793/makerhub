import { apiRequest } from "./client.js";

export function createShare(modelKeys = [], options = {}, publicBaseUrl) {
  const keys = Array.isArray(modelKeys)
    ? modelKeys.map((k) => String(k)).filter(Boolean)
    : [String(modelKeys)].filter(Boolean);
  const body = {
    model_keys: keys,
    options: options || {},
  };
  if (
    publicBaseUrl !== undefined &&
    publicBaseUrl !== null &&
    String(publicBaseUrl).trim() !== ""
  ) {
    body.public_base_url = String(publicBaseUrl).trim();
  }
  return apiRequest("/api/sharing/create", {
    method: "POST",
    body,
  });
}

export function listShares() {
  return apiRequest("/api/sharing/shares");
}

export function revokeShare(shareId) {
  return apiRequest(`/api/sharing/shares/${encodeURIComponent(shareId)}`, {
    method: "DELETE",
  });
}

export function cleanupExpiredShares() {
  return apiRequest("/api/sharing/shares/cleanup", {
    method: "POST",
    body: { include_expired: true },
  });
}

export function previewShareImport(shareCode) {
  return apiRequest("/api/sharing/receive/preview", {
    method: "POST",
    body: { share_code: String(shareCode || "").trim() },
  });
}

export function importShare(shareCode) {
  return apiRequest("/api/sharing/receive/import", {
    method: "POST",
    body: { share_code: String(shareCode || "").trim() },
  });
}

export function getSharingConfig() {
  return apiRequest("/api/config/sharing");
}

export function saveSharingConfig(payload) {
  return apiRequest("/api/config/sharing", {
    method: "POST",
    body: payload,
  });
}

export function testSharingConfig(payload) {
  return apiRequest("/api/config/sharing/test", {
    method: "POST",
    body: payload,
  });
}

export function generateMobileToken(enabled = true) {
  return apiRequest("/api/config/mobile-import/token", {
    method: "POST",
    body: { enabled: Boolean(enabled) },
  });
}

export function disableMobileToken() {
  return apiRequest("/api/config/mobile-import/disable", {
    method: "POST",
    body: {},
  });
}
