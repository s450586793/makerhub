import { onMounted, onUnmounted, ref } from "vue";
import * as apiClient from "../api/client.js";
import { subscribeEvents } from "./events.js";

const DEBOUNCE_MS = 300;

const items = ref([]);
const error = ref("");

let refCount = 0;
let unsubscribe = null;
let debounceTimer = null;

function performRequest(method, path, body) {
  if (typeof apiClient.request === "function") {
    return body === undefined
      ? apiClient.request(method, path)
      : apiClient.request(method, path, body);
  }
  return apiClient.apiRequest(path, { method, body });
}

export async function refresh() {
  try {
    const data = await performRequest("GET", "/api/verification/attention");
    items.value = Array.isArray(data?.items) ? data.items : [];
    error.value = "";
  } catch (err) {
    error.value = `无法获取待处理事项：${err?.message || "未知错误"}`;
  }
}

function scheduleRefresh() {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
  }
  debounceTimer = setTimeout(() => {
    debounceTimer = null;
    void refresh();
  }, DEBOUNCE_MS);
}

export function useAttention() {
  onMounted(() => {
    refCount += 1;
    if (refCount === 1) {
      void refresh();
      unsubscribe = subscribeEvents(["gate.", "verification."], scheduleRefresh);
    }
  });

  onUnmounted(() => {
    refCount = Math.max(0, refCount - 1);
    if (refCount === 0) {
      if (debounceTimer !== null) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      if (unsubscribe) {
        unsubscribe();
        unsubscribe = null;
      }
    }
  });

  return { items, error, refresh };
}
