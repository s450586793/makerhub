import { apiRequest } from "./client.js";

export function listJobs({ state, kind, site, limit = 50, beforeId } = {}) {
  const params = new URLSearchParams();
  const entries = { state, kind, site, limit, before_id: beforeId };
  for (const [key, value] of Object.entries(entries)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  const qs = params.toString();
  return apiRequest(qs ? `/api/jobs?${qs}` : "/api/jobs");
}

export function getJobCounts() {
  return apiRequest("/api/jobs/counts");
}

export function getJob(id) {
  return apiRequest(`/api/jobs/${id}`);
}

export function cancelJob(id) {
  return apiRequest(`/api/jobs/${id}/cancel`, { method: "POST" });
}

export function retryJob(id) {
  return apiRequest(`/api/jobs/${id}/retry`, { method: "POST" });
}
