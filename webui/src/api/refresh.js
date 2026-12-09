import { apiRequest } from "./client.js";

export function getRefreshOverview() {
  return apiRequest("/api/source-refresh");
}

export function saveRefreshConfig(cfg) {
  return apiRequest("/api/source-refresh/config", {
    method: "PUT",
    body: cfg,
  });
}

export function runRefresh() {
  return apiRequest("/api/source-refresh/run", {
    method: "POST",
  });
}

export function refreshModel(modelId) {
  return apiRequest(`/api/source-refresh/models/${modelId}`, {
    method: "POST",
  });
}
