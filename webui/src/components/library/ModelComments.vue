<template>
  <section class="model-section model-comments">
    <h2 class="model-section__title">
      评论<span v-if="displayTotal > 0" class="model-comments__count">（{{ displayTotal }}）</span>
    </h2>

    <div class="model-comments__card surface">
      <div v-if="errorText" class="error-banner" role="alert">
        <span class="error-banner__text">{{ errorText }}</span>
      </div>

      <div v-if="loading && !items.length" class="model-comments__empty">
        正在加载评论...
      </div>

      <div v-else-if="!items.length" class="model-comments__empty">
        暂无评论
      </div>

      <ul v-else class="comment-list">
        <li
          v-for="comment in items"
          :key="comment.id"
          class="comment-item"
        >
          <div class="comment-item__header">
            <span class="comment-item__author">
              {{ comment.author?.name || "匿名用户" }}
            </span>
            <time
              v-if="comment.commented_at"
              class="comment-item__time"
              :datetime="comment.commented_at"
            >
              {{ formatShanghaiTime(comment.commented_at) }}
            </time>
          </div>

          <p class="comment-item__content">{{ comment.content }}</p>

          <div v-if="comment.images?.length" class="comment-item__images">
            <img
              v-for="(img, idx) in comment.images"
              :key="imageSrc(img) || idx"
              :src="imageSrc(img)"
              alt="评论图片"
              class="comment-item__thumb"
              loading="lazy"
            />
          </div>

          <ul v-if="comment.replies?.length" class="comment-replies">
            <li
              v-for="reply in comment.replies"
              :key="reply.id"
              class="comment-reply"
            >
              <div class="comment-item__header">
                <span class="comment-item__author">
                  {{ reply.author?.name || "匿名用户" }}
                </span>
                <time
                  v-if="reply.commented_at"
                  class="comment-item__time"
                  :datetime="reply.commented_at"
                >
                  {{ formatShanghaiTime(reply.commented_at) }}
                </time>
              </div>

              <p class="comment-item__content">{{ reply.content }}</p>

              <div v-if="reply.images?.length" class="comment-item__images">
                <img
                  v-for="(img, idx) in reply.images"
                  :key="imageSrc(img) || idx"
                  :src="imageSrc(img)"
                  alt="回复图片"
                  class="comment-item__thumb"
                  loading="lazy"
                />
              </div>
            </li>
          </ul>
        </li>
      </ul>

      <div v-if="nextOffset !== null" class="model-comments__footer">
        <button
          type="button"
          class="btn"
          data-test="more-comments"
          :disabled="loadingMore"
          @click="loadMore"
        >
          {{ loadingMore ? "加载中..." : "加载更多评论" }}
        </button>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { listComments } from "../../api/library.js";

const PAGE_SIZE = 20;

const shanghaiFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const props = defineProps({
  modelKey: {
    type: [String, Number],
    required: true,
  },
  total: {
    type: Number,
    default: 0,
  },
});

const items = ref([]);
const nextOffset = ref(null);
const serverTotal = ref(null);
const loading = ref(false);
const loadingMore = ref(false);
const errorText = ref("");

const displayTotal = computed(() =>
  serverTotal.value !== null ? serverTotal.value : props.total,
);

function formatShanghaiTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const parts = {};
  for (const part of shanghaiFormatter.formatToParts(date)) {
    if (part.type !== "literal") {
      parts[part.type] = part.value;
    }
  }
  const hour = parts.hour === "24" ? "00" : parts.hour;
  return `${parts.year}-${parts.month}-${parts.day} ${hour}:${parts.minute}`;
}

function imageSrc(img) {
  if (!img) return "";
  return typeof img === "string" ? img : img.url || img.src || "";
}

async function loadInitial() {
  loading.value = true;
  errorText.value = "";
  items.value = [];
  nextOffset.value = null;
  try {
    const res = await listComments(props.modelKey, 0, PAGE_SIZE);
    items.value = res.items || [];
    nextOffset.value = res.next_offset ?? null;
    if (typeof res.total === "number") {
      serverTotal.value = res.total;
    }
  } catch (err) {
    errorText.value = err?.message || "加载评论失败";
  } finally {
    loading.value = false;
  }
}

async function loadMore() {
  if (nextOffset.value === null || loadingMore.value) return;
  loadingMore.value = true;
  errorText.value = "";
  try {
    const res = await listComments(props.modelKey, nextOffset.value, PAGE_SIZE);
    items.value = [...items.value, ...(res.items || [])];
    nextOffset.value = res.next_offset ?? null;
    if (typeof res.total === "number") {
      serverTotal.value = res.total;
    }
  } catch (err) {
    errorText.value = err?.message || "加载更多评论失败";
  } finally {
    loadingMore.value = false;
  }
}

onMounted(loadInitial);
watch(
  () => props.modelKey,
  (next, prev) => {
    if (next !== prev) loadInitial();
  },
);
</script>

<style scoped>
.model-comments {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.model-section__title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}

.model-comments__count {
  color: var(--muted);
  font-weight: 400;
}

.model-comments__card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-4);
}

.error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--danger);
  border-radius: var(--radius-md);
  background: var(--danger-soft);
  color: var(--danger);
}

.model-comments__empty {
  color: var(--muted);
  font-size: var(--text-sm);
}

.comment-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  margin: 0;
  padding: 0;
  list-style: none;
}

.comment-item {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--border);
}

.comment-item:last-child {
  padding-bottom: 0;
  border-bottom: none;
}

.comment-item__header {
  display: flex;
  align-items: baseline;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.comment-item__author {
  font-weight: 600;
  font-size: var(--text-sm);
}

.comment-item__time {
  color: var(--muted);
  font-size: var(--text-xs);
}

.comment-item__content {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.6;
  font-size: var(--text-sm);
}

.comment-item__images {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.comment-item__thumb {
  width: 72px;
  height: 72px;
  object-fit: cover;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
}

.comment-replies {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: var(--space-2) 0 0;
  padding: var(--space-2) 0 var(--space-2) var(--space-4);
  border-left: 2px solid var(--border);
  list-style: none;
}

.comment-reply {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}

.model-comments__footer {
  display: flex;
  justify-content: center;
  padding-top: var(--space-2);
}
</style>
