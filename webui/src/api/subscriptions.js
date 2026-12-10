import { apiRequest } from "./client.js";

export function listSubscriptions() {
  return apiRequest("/api/subscriptions");
}

export function createSubscription(body) {
  return apiRequest("/api/subscriptions", { method: "POST", body });
}

export function updateSubscription(id, body) {
  return apiRequest(`/api/subscriptions/${id}`, { method: "PUT", body });
}

export function deleteSubscription(id) {
  return apiRequest(`/api/subscriptions/${id}`, { method: "DELETE" });
}

export function syncSubscription(id) {
  return apiRequest(`/api/subscriptions/${id}/sync`, { method: "POST" });
}

export function importFollows(site, kinds) {
  return apiRequest("/api/subscriptions/import-follows", {
    method: "POST",
    body: { site, kinds },
  });
}

export function getSubscriptionDefaults() {
  return apiRequest("/api/subscriptions/settings");
}

export function saveSubscriptionDefaults(body) {
  return apiRequest("/api/subscriptions/settings", { method: "PUT", body });
}

export function listSourceCards(sort) {
  const params = new URLSearchParams();
  if (sort) {
    params.set("sort", sort);
  }
  const qs = params.toString();
  return apiRequest(qs ? `/api/source-library?${qs}` : "/api/source-library");
}

export function listSourceModels(id, { page, pageSize, state, signal } = {}, options = {}) {
  const params = new URLSearchParams();
  if (page !== undefined && page !== null) {
    params.set("page", String(page));
  }
  if (pageSize !== undefined && pageSize !== null) {
    params.set("page_size", String(pageSize));
  }
  if (state) {
    params.set("state", state);
  }
  const qs = params.toString();
  return apiRequest(
    qs ? `/api/source-library/sources/${id}?${qs}` : `/api/source-library/sources/${id}`,
    { signal: options?.signal ?? signal },
  );
}
