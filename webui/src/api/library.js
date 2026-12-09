import { apiRequest } from "./client.js";

export function encodeModelKey(key) {
  return String(key).split("/").map(encodeURIComponent).join("/");
}

const STATUS_PARAM_MAP = {
  favorite: { favorite: true },
  printed: { printed: true },
  missing_3mf: { missing_3mf: true },
  source_deleted: { source_deleted: true },
  deleted: { deleted: "only" },
};

export function filtersToParams(filters = {}) {
  const params = {};
  for (const [key, val] of Object.entries(filters)) {
    if (key === "status") {
      if (val && STATUS_PARAM_MAP[val]) {
        Object.assign(params, STATUS_PARAM_MAP[val]);
      }
      continue;
    }
    if (val !== "" && val !== null && val !== undefined && val !== false) {
      params[key] = val;
    }
  }
  return params;
}

function buildQuery(params = {}) {
  const search = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val === "" || val === null || val === undefined || val === false) {
      continue;
    }
    search.set(key, String(val));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export function listModels(params = {}) {
  return apiRequest(`/api/models${buildQuery(params)}`, { method: "GET" });
}

export function getModel(key) {
  return apiRequest(`/api/models/${encodeModelKey(key)}`, { method: "GET" });
}

export function listComments(key, offset, limit) {
  return apiRequest(
    `/api/models/${encodeModelKey(key)}/comments${buildQuery({ offset, limit })}`,
    { method: "GET" },
  );
}

export function setFlag(key, flag, value) {
  return apiRequest(`/api/models/flags/${encodeURIComponent(flag)}`, {
    method: "POST",
    body: { model_dir: String(key), value },
  });
}

export function softDelete(keys) {
  return apiRequest("/api/models/delete", {
    method: "POST",
    body: { model_dirs: keys.map(String) },
  });
}

export function listTags(q = "", limit = 20) {
  return apiRequest(`/api/models/tags${buildQuery({ q, limit })}`, {
    method: "GET",
  });
}

export function listAuthors(q = "", limit = 20) {
  return apiRequest(`/api/models/authors${buildQuery({ q, limit })}`, {
    method: "GET",
  });
}

export function uploadAttachment(
  key,
  file,
  { name = "", category = "other" } = {},
) {
  const form = new FormData();
  form.append("file", file);
  form.append("name", name);
  form.append("category", category);
  return apiRequest(`/api/models/${encodeModelKey(key)}/attachments`, {
    method: "POST",
    body: form,
  });
}

export function deleteAttachment(key, id) {
  return apiRequest(
    `/api/models/${encodeModelKey(key)}/attachments/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );
}

export function createBambuLink(key, fileId) {
  return apiRequest(`/api/models/${encodeModelKey(key)}/bambu-studio-link`, {
    method: "POST",
    body: { file_id: fileId },
  });
}

export function downloadAllUrl(key) {
  return `/api/models/${encodeModelKey(key)}/download-all`;
}
