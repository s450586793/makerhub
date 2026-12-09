import { apiRequest } from "./client.js";
import { encodeModelKey } from "./library.js";

export function uploadLocalFiles(files, paths = []) {
  const form = new FormData();
  for (const file of files || []) {
    form.append("files", file);
  }
  if (Array.isArray(paths) && paths.length > 0) {
    for (const relPath of paths) {
      form.append("paths", String(relPath));
    }
  }
  return apiRequest("/api/local-library/import", {
    method: "POST",
    body: form,
  });
}

export function scanInbox() {
  return apiRequest("/api/local-library/scan", {
    method: "POST",
  });
}

export function mergeLocalModels(targetKey, sourceKeys) {
  return apiRequest("/api/local-library/merge", {
    method: "POST",
    body: {
      target_key: String(targetKey),
      source_keys: (sourceKeys || []).map((k) => String(k)),
    },
  });
}

export function updateLocalMetadata(key, { title, description } = {}) {
  return apiRequest(`/api/models/${encodeModelKey(key)}/local/metadata`, {
    method: "PATCH",
    body: { title, description },
  });
}

export function uploadLocalModelFile(key, file) {
  const form = new FormData();
  form.append("file", file);
  return apiRequest(`/api/models/${encodeModelKey(key)}/local/files`, {
    method: "POST",
    body: form,
  });
}

export function deleteLocalModelFile(key, fileId) {
  return apiRequest(
    `/api/models/${encodeModelKey(key)}/local/files/${encodeURIComponent(fileId)}`,
    { method: "DELETE" },
  );
}

export function uploadLocalModelImage(key, file) {
  const form = new FormData();
  form.append("file", file);
  return apiRequest(`/api/models/${encodeModelKey(key)}/local/images`, {
    method: "POST",
    body: form,
  });
}

export function setLocalCoverImage(key, relPath) {
  return apiRequest(`/api/models/${encodeModelKey(key)}/local/images/cover`, {
    method: "POST",
    body: { rel_path: relPath },
  });
}

export function deleteLocalModelImage(key, relPath) {
  return apiRequest(
    `/api/models/${encodeModelKey(key)}/local/images?rel_path=${encodeURIComponent(String(relPath))}`,
    { method: "DELETE" },
  );
}
