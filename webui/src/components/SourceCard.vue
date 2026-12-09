<template>
  <article
    class="source-card surface"
    :class="{ 'source-card--disabled': card.enabled === false }"
    tabindex="0"
    role="button"
    @click="emit('open', card.subscription_id)"
    @keydown.enter.self="emit('open', card.subscription_id)"
  >
    <header class="source-card__head">
      <div class="source-card__avatar">
        <img
          v-if="card.avatar_url"
          :src="card.avatar_url"
          :alt="card.name"
          loading="lazy"
        />
        <span v-else class="source-card__avatar-fallback" aria-hidden="true">
          {{ titleInitial }}
        </span>
      </div>

      <div class="source-card__info">
        <div class="source-card__title-row">
          <h2 class="source-card__name" :title="card.name">{{ card.name }}</h2>
          <span v-if="card.enabled === false" class="source-card__badge source-card__badge--muted">
            已停用
          </span>
        </div>
        <div class="source-card__meta">
          <span class="source-card__badge">{{ siteLabel }}</span>
          <span class="source-card__kind">{{ kindLabel }}</span>
          <span class="source-card__counts">{{ archivedCount }}/{{ discoveredCount }}</span>
        </div>
      </div>

      <button
        type="button"
        class="btn source-card__sync-btn"
        data-test="sync"
        :disabled="busy"
        @click.stop="emit('sync', card.subscription_id)"
      >
        {{ busy ? "同步中" : "同步" }}
      </button>
    </header>

    <div class="source-card__previews">
      <div
        v-for="(url, index) in previewSlots"
        :key="`preview-${index}`"
        class="source-card__preview-tile"
      >
        <img
          v-if="url"
          :src="url"
          :alt="`${card.name} 预览 ${index + 1}`"
          loading="lazy"
        />
        <span v-else class="source-card__preview-empty" aria-hidden="true" />
      </div>
    </div>

    <p v-if="card.last_error?.message" class="source-card__error" :title="card.last_error.code">
      {{ card.last_error.message }}
    </p>
  </article>
</template>

<script setup>
import { computed } from "vue";

const KIND_LABELS = {
  author: "作者",
  favorites: "收藏夹",
  collection: "合集",
};

const SITE_LABELS = {
  global: "国际站",
  cn: "国内站",
};

const props = defineProps({
  card: {
    type: Object,
    required: true,
  },
  busy: {
    type: Boolean,
    default: false,
  },
});

const emit = defineEmits(["open", "sync"]);

const titleInitial = computed(() => {
  const name = String(props.card?.name || "").trim();
  return name ? name.slice(0, 1).toUpperCase() : "S";
});

const kindLabel = computed(() => KIND_LABELS[props.card?.kind] || props.card?.kind || "—");
const siteLabel = computed(() => SITE_LABELS[props.card?.site] || props.card?.site || "—");
const archivedCount = computed(() => Number(props.card?.counts?.archived ?? 0));
const discoveredCount = computed(() => Number(props.card?.counts?.discovered ?? 0));

const previewSlots = computed(() => {
  const raw = Array.isArray(props.card?.previews) ? props.card.previews.slice(0, 4) : [];
  while (raw.length < 4) {
    raw.push(null);
  }
  return raw;
});
</script>

<style scoped>
.source-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.source-card:hover {
  border-color: var(--border-strong);
  box-shadow: var(--shadow-2);
}

.source-card--disabled {
  opacity: 0.78;
}

.source-card__head {
  display: flex;
  align-items: flex-start;
  gap: var(--space-3);
}

.source-card__avatar {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  overflow: hidden;
  background: var(--surface-soft);
  border: 1px solid var(--border);
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.source-card__avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.source-card__avatar-fallback {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--muted);
}

.source-card__info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.source-card__title-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
}

.source-card__name {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.source-card__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  font-size: var(--text-xs);
  color: var(--muted);
}

.source-card__badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  color: var(--text);
  font-size: var(--text-xs);
}

.source-card__badge--muted {
  color: var(--muted);
}

.source-card__counts {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}

.source-card__sync-btn {
  min-height: 28px;
  padding: 0 var(--space-2);
  font-size: var(--text-xs);
  flex-shrink: 0;
}

.source-card__previews {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-2);
}

.source-card__preview-tile {
  aspect-ratio: 1 / 1;
  border-radius: var(--radius-sm);
  overflow: hidden;
  background: var(--cover-bg);
  border: 1px solid var(--border);
}

.source-card__preview-tile img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.source-card__preview-empty {
  display: block;
  width: 100%;
  height: 100%;
  background: var(--surface-soft);
}

.source-card__error {
  margin: 0;
  padding: var(--space-2);
  border-radius: var(--radius-sm);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--text-xs);
  word-break: break-word;
}
</style>
