<template>
  <div
    class="gallery surface"
    tabindex="0"
    aria-label="模型图库"
    @keydown="onKeydown"
  >
    <div v-if="hasImages" class="gallery__main">
      <img
        :src="currentSrc"
        :alt="title ? `${title} 预览图 ${activeIndex + 1}` : `预览图 ${activeIndex + 1}`"
        class="gallery__img"
      />

      <template v-if="images.length > 1">
        <button
          type="button"
          class="gallery__nav gallery__nav--prev"
          data-test="gallery-prev"
          aria-label="上一张图片"
          @click="step(-1)"
        >
          <ChevronLeft :size="20" aria-hidden="true" />
        </button>
        <button
          type="button"
          class="gallery__nav gallery__nav--next"
          data-test="gallery-next"
          aria-label="下一张图片"
          @click="step(1)"
        >
          <ChevronRight :size="20" aria-hidden="true" />
        </button>
        <span class="gallery__counter">
          {{ activeIndex + 1 }} / {{ images.length }}
        </span>
      </template>
    </div>

    <div v-else class="gallery__empty">
      <ImageIcon :size="32" aria-hidden="true" />
      <span>暂无预览图</span>
    </div>

    <div v-if="images.length > 1" class="gallery__thumbs" role="list">
      <button
        v-for="(img, idx) in images"
        :key="img.id ?? idx"
        type="button"
        class="gallery__thumb"
        :class="{ 'gallery__thumb--active': idx === activeIndex }"
        data-test="gallery-thumb"
        :aria-label="`切换到第 ${idx + 1} 张图片`"
        :aria-current="idx === activeIndex ? 'true' : undefined"
        @click="activeIndex = idx"
      >
        <img
          :src="imageSrc(img)"
          :alt="title ? `${title} 缩略图 ${idx + 1}` : `缩略图 ${idx + 1}`"
          loading="lazy"
        />
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { ChevronLeft, ChevronRight, Image as ImageIcon } from "@lucide/vue";

const props = defineProps({
  images: {
    type: Array,
    default: () => [],
  },
  title: {
    type: String,
    default: "",
  },
});

const activeIndex = ref(0);

watch(
  () => props.images,
  (list) => {
    if (!Array.isArray(list) || activeIndex.value >= list.length) {
      activeIndex.value = 0;
    }
  },
);

const hasImages = computed(() => Array.isArray(props.images) && props.images.length > 0);

function imageSrc(img) {
  return img?.url || img?.remote_url || "";
}

const currentSrc = computed(() => {
  if (!hasImages.value) return "";
  return imageSrc(props.images[activeIndex.value]);
});

function step(delta) {
  const len = props.images.length;
  if (len <= 1) return;
  activeIndex.value = (activeIndex.value + delta + len) % len;
}

function onKeydown(event) {
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    step(-1);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    step(1);
  }
}
</script>

<style scoped>
.gallery {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3);
  outline: none;
}

.gallery:focus-visible {
  box-shadow: 0 0 0 var(--focus-outline-width) var(--focus-outline);
}

.gallery__main {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  aspect-ratio: 4 / 3;
  overflow: hidden;
  border-radius: var(--radius-md);
  background: var(--cover-bg);
}

.gallery__img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.gallery__nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text);
  cursor: pointer;
  opacity: 0.88;
  transition: opacity 0.15s ease, background-color 0.15s ease;
}

.gallery__nav:hover {
  opacity: 1;
  background: var(--surface-soft);
}

.gallery__nav--prev {
  left: var(--space-3);
}

.gallery__nav--next {
  right: var(--space-3);
}

.gallery__counter {
  position: absolute;
  right: var(--space-3);
  bottom: var(--space-3);
  padding: 2px var(--space-2);
  border-radius: var(--radius-sm);
  background: rgba(17, 24, 39, 0.72);
  color: #ffffff;
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.gallery__empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-2);
  aspect-ratio: 4 / 3;
  border-radius: var(--radius-md);
  background: var(--cover-bg);
  color: var(--muted);
  font-size: var(--text-sm);
}

.gallery__thumbs {
  display: flex;
  gap: var(--space-2);
  overflow-x: auto;
  padding-bottom: 2px;
}

.gallery__thumb {
  flex: 0 0 auto;
  width: 64px;
  height: 48px;
  padding: 0;
  overflow: hidden;
  border: 2px solid transparent;
  border-radius: var(--radius-sm);
  background: var(--cover-bg);
  cursor: pointer;
  opacity: 0.72;
  transition: opacity 0.15s ease, border-color 0.15s ease;
}

.gallery__thumb:hover {
  opacity: 1;
}

.gallery__thumb--active {
  border-color: var(--brand);
  opacity: 1;
}

.gallery__thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
</style>
