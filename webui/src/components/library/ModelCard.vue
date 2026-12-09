<template>
  <article class="model-card surface" :class="{ 'model-card--selected': selected }">
    <div class="model-card__media">
      <label v-if="selectable" class="model-card__select">
        <input
          type="checkbox"
          data-test="select"
          :checked="selected"
          :disabled="busy"
          aria-label="选择模型"
          @change="emit('select', $event.target.checked)"
        />
      </label>

      <RouterLink :to="model.detail_path" class="model-card__media-link">
        <img
          v-if="model.cover_url"
          :src="model.cover_url"
          :alt="model.title"
          loading="lazy"
          class="model-card__cover"
        />
        <div v-else class="model-card__placeholder" aria-hidden="true">
          {{ placeholderChar }}
        </div>
      </RouterLink>

      <div v-if="hasBadges" class="model-card__badges">
        <span
          v-if="(model.missing_3mf_count ?? 0) > 0"
          class="model-card__badge model-card__badge--warning"
        >
          缺 3MF
        </span>
        <span
          v-if="model.flags?.source_deleted"
          class="model-card__badge model-card__badge--danger"
        >
          源端已删除
        </span>
      </div>
    </div>

    <div class="model-card__body">
      <RouterLink :to="model.detail_path" class="model-card__title" :title="model.title">
        {{ model.title }}
      </RouterLink>

      <div class="model-card__meta">
        <span class="model-card__source">{{ model.source_label }}</span>
        <span v-if="model.author?.name" class="model-card__author">
          {{ model.author.name }}
        </span>
      </div>

      <div class="model-card__stats">
        <span class="model-card__stat" title="下载">
          <Download :size="13" aria-hidden="true" />
          {{ model.stats?.downloads ?? 0 }}
        </span>
        <span class="model-card__stat" title="点赞">
          <Heart :size="13" aria-hidden="true" />
          {{ model.stats?.likes ?? 0 }}
        </span>
        <span class="model-card__stat" title="打印">
          <Printer :size="13" aria-hidden="true" />
          {{ model.stats?.prints ?? 0 }}
        </span>
      </div>
    </div>

    <div class="model-card__actions">
      <template v-if="model.flags?.deleted">
        <button
          type="button"
          class="btn btn--primary model-card__btn"
          data-test="restore"
          :disabled="busy"
          @click="emit('restore')"
        >
          <RotateCcw :size="14" aria-hidden="true" />
          <span>恢复</span>
        </button>
      </template>
      <template v-else>
        <button
          type="button"
          class="btn model-card__btn"
          :class="{ 'model-card__btn--active': model.flags?.favorite }"
          data-test="flag-favorite"
          :aria-pressed="String(Boolean(model.flags?.favorite))"
          :disabled="busy"
          @click="emit('toggle-flag', 'favorite', !model.flags?.favorite)"
        >
          <Heart :size="14" aria-hidden="true" />
          <span>收藏</span>
        </button>
        <button
          type="button"
          class="btn model-card__btn"
          :class="{ 'model-card__btn--active': model.flags?.printed }"
          data-test="flag-printed"
          :aria-pressed="String(Boolean(model.flags?.printed))"
          :disabled="busy"
          @click="emit('toggle-flag', 'printed', !model.flags?.printed)"
        >
          <Printer :size="14" aria-hidden="true" />
          <span>已打印</span>
        </button>
      </template>
    </div>
  </article>
</template>

<script setup>
import { computed } from "vue";
import { RouterLink } from "vue-router";
import { Download, Heart, Printer, RotateCcw } from "@lucide/vue";

const props = defineProps({
  model: {
    type: Object,
    required: true,
  },
  selectable: {
    type: Boolean,
    default: false,
  },
  selected: {
    type: Boolean,
    default: false,
  },
  busy: {
    type: Boolean,
    default: false,
  },
});

const emit = defineEmits(["toggle-flag", "select", "restore"]);

const placeholderChar = computed(() => {
  const title = String(props.model?.title ?? "").trim();
  return title ? title.charAt(0).toUpperCase() : "?";
});

const hasBadges = computed(() => {
  return (
    (props.model?.missing_3mf_count ?? 0) > 0 ||
    Boolean(props.model?.flags?.source_deleted)
  );
});
</script>

<style scoped>
.model-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border-radius: var(--radius-lg);
  background: var(--surface);
  border: 1px solid var(--border);
  transition: border-color 0.15s ease;
}

.model-card:hover {
  border-color: var(--border-strong);
}

.model-card--selected {
  border-color: var(--brand);
}

.model-card__media {
  position: relative;
  aspect-ratio: 4 / 3;
  background: var(--cover-bg);
  overflow: hidden;
  border-bottom: 1px solid var(--border);
}

.model-card__media-link {
  display: block;
  width: 100%;
  height: 100%;
}

.model-card__cover {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.model-card__placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  font-size: var(--text-2xl);
  font-weight: 700;
  color: var(--muted);
  background: var(--surface-soft);
}

.model-card__select {
  position: absolute;
  top: var(--space-2);
  left: var(--space-2);
  z-index: 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: var(--radius-sm);
  background: var(--surface);
  border: 1px solid var(--border-strong);
  cursor: pointer;
}

.model-card__badges {
  position: absolute;
  top: var(--space-2);
  right: var(--space-2);
  z-index: 2;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--space-1);
  pointer-events: none;
}

.model-card__badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 6px;
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  font-weight: 500;
  line-height: 1.3;
  border: 1px solid var(--border);
  background: var(--surface);
}

.model-card__badge--warning {
  color: var(--color-warning);
  border-color: var(--color-warning);
}

.model-card__badge--danger {
  color: var(--danger);
  background: var(--danger-soft);
  border-color: var(--danger);
}

.model-card__body {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3);
  flex: 1;
}

.model-card__title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text);
  line-height: 1.4;
}

.model-card__title:hover {
  color: var(--brand);
}

.model-card__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  font-size: var(--text-xs);
  color: var(--muted);
}

.model-card__source,
.model-card__author {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-card__stats {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-top: auto;
  font-size: var(--text-xs);
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.model-card__stat {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
}

.model-card__actions {
  display: flex;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3) var(--space-3);
  border-top: 1px solid var(--border);
}

.model-card__btn {
  flex: 1;
  min-height: 30px;
  padding: 0 var(--space-2);
  font-size: var(--text-xs);
}

.model-card__btn--active {
  background: var(--brand-soft);
  border-color: var(--brand);
  color: var(--brand);
}
</style>
