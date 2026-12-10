import { apiRequest } from "./client.js";

export function fetchLogs({ level, scope, q, since, before_id, limit } = {}) {
  const params = new URLSearchParams();
  const entries = { level, scope, q, since, before_id, limit };
  for (const [key, value] of Object.entries(entries)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  const qs = params.toString();
  return apiRequest(qs ? `/api/logs?${qs}` : "/api/logs");
}

export function getUiSettings() {
  return apiRequest("/api/settings/ui");
}

export function saveUiSettings({ theme }) {
  return apiRequest("/api/settings/ui", {
    method: "PUT",
    body: { theme },
  });
}
