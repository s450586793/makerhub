<template>
  <div class="model-filter-bar surface">
    <div class="model-filter-bar__search">
      <Search :size="15" class="model-filter-bar__search-icon" aria-hidden="true" />
      <input
        v-model="localQ"
        type="search"
        class="input model-filter-bar__search-input"
        aria-label="搜索模型"
        placeholder="搜索标题、作者、标签..."
        @keydown.enter="commitSearch"
        @blur="commitSearch"
      />
    </div>

    <select
      :value="modelValue.source"
      class="model-filter-bar__select"
      aria-label="来源筛选"
      @change="updateField('source', $event.target.value)"
    >
      <option
        v-for="opt in sourceOptions"
        :key="opt.value"
        :value="opt.value"
      >
        {{ formatSourceOption(opt) }}
      </option>
    </select>

    <div class="model-filter-bar__combo">
      <input
        :value="modelValue.tag"
        type="text"
        list="library-tags-datalist"
        class="input"
        aria-label="标签筛选"
        placeholder="标签"
        @input="onTagInput($event.target.value)"
        @change="updateField('tag', $event.target.value)"
      />
      <datalist id="library-tags-datalist">
        <option v-for="item in tagSuggestions" :key="item" :value="item" />
      </datalist>
    </div>

    <div class="model-filter-bar__combo">
      <input
        :value="modelValue.author"
        type="text"
        list="library-authors-datalist"
        class="input"
        aria-label="作者筛选"
        placeholder="作者"
        @input="onAuthorInput($event.target.value)"
        @change="updateField('author', $event.target.value)"
      />
      <datalist id="library-authors-datalist">
        <option v-for="item in authorSuggestions" :key="item" :value="item" />
      </datalist>
    </div>

    <select
      :value="modelValue.status"
      class="model-filter-bar__select"
      aria-label="状态筛选"
      @change="updateField('status', $event.target.value)"
    >
      <option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">
        {{ opt.label }}
      </option>
    </select>

    <select
      :value="modelValue.sort"
      class="model-filter-bar__select"
      aria-label="排序方式"
      @change="updateField('sort', $event.target.value)"
    >
      <option v-for="opt in sortOptions" :key="opt.value" :value="opt.value">
        {{ opt.label }}
      </option>
    </select>

    <button
      type="button"
      class="btn model-filter-bar__reset"
      data-test="reset"
      @click="emit('reset')"
    >
      <RotateCcw :size="14" aria-hidden="true" />
      <span>重置</span>
    </button>
  </div>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from "vue";
import { RotateCcw, Search } from "@lucide/vue";
import { listAuthors, listTags } from "../../api/library.js";

const props = defineProps({
  modelValue: {
    type: Object,
    required: true,
  },
  sourceCounts: {
    type: Object,
    default: () => ({}),
  },
});

const emit = defineEmits(["update:modelValue", "reset"]);

const sourceOptions = [
  { value: "all", label: "全部来源" },
  { value: "cn", label: "MakerWorld 国内" },
  { value: "global", label: "MakerWorld 国际" },
  { value: "local", label: "本地导入" },
];

const statusOptions = [
  { value: "", label: "全部状态" },
  { value: "favorite", label: "已收藏" },
  { value: "printed", label: "已打印" },
  { value: "missing_3mf", label: "缺 3MF" },
  { value: "source_deleted", label: "源端已删除" },
  { value: "deleted", label: "回收站" },
];

const sortOptions = [
  { value: "collectDate", label: "采集时间" },
  { value: "publishDate", label: "发布时间" },
  { value: "downloads", label: "下载量" },
  { value: "likes", label: "点赞数" },
  { value: "prints", label: "打印数" },
];

const localQ = ref(props.modelValue?.q ?? "");
watch(
  () => props.modelValue?.q,
  (val) => {
    localQ.value = val ?? "";
  },
);

const tagSuggestions = ref([]);
const authorSuggestions = ref([]);
let tagTimer = null;
let authorTimer = null;

function formatSourceOption(opt) {
  const count = props.sourceCounts?.[opt.value];
  if (count === undefined || count === null) {
    return opt.label;
  }
  return `${opt.label} (${count})`;
}

function updateField(key, value) {
  emit("update:modelValue", {
    ...props.modelValue,
    [key]: value,
  });
}

function commitSearch() {
  if (localQ.value === (props.modelValue?.q ?? "")) {
    return;
  }
  updateField("q", localQ.value);
}

function onTagInput(val) {
  clearTimeout(tagTimer);
  tagTimer = setTimeout(async () => {
    try {
      const res = await listTags(val);
      tagSuggestions.value = Array.isArray(res?.items) ? res.items : [];
    } catch {
      tagSuggestions.value = [];
    }
  }, 250);
}

function onAuthorInput(val) {
  clearTimeout(authorTimer);
  authorTimer = setTimeout(async () => {
    try {
      const res = await listAuthors(val);
      authorSuggestions.value = Array.isArray(res?.items) ? res.items : [];
    } catch {
      authorSuggestions.value = [];
    }
  }, 250);
}

onBeforeUnmount(() => {
  clearTimeout(tagTimer);
  clearTimeout(authorTimer);
});
</script>

<style scoped>
.model-filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3);
  border-radius: var(--radius-lg);
}

.model-filter-bar__search {
  position: relative;
  flex: 1 1 220px;
  min-width: 180px;
}

.model-filter-bar__search-icon {
  position: absolute;
  left: var(--space-3);
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted);
  pointer-events: none;
}

.model-filter-bar__search-input {
  padding-left: calc(var(--space-3) + 20px);
}

.model-filter-bar__select {
  width: auto;
  min-width: 132px;
}

.model-filter-bar__combo {
  flex: 0 1 140px;
  min-width: 110px;
}

.model-filter-bar__reset {
  flex-shrink: 0;
}

@media (max-width: 768px) {
  .model-filter-bar__search,
  .model-filter-bar__select,
  .model-filter-bar__combo {
    flex: 1 1 100%;
    width: 100%;
  }
}
</style>
