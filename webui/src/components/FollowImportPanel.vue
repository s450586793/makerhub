<template>
  <section class="surface follow-import" aria-label="关注导入">
    <div class="follow-import__header">
      <h2 class="settings-section__title">关注导入</h2>
      <span class="form-hint">按站点导入已关注的作者、默认收藏夹与合集</span>
    </div>

    <p v-if="errorMessage" class="form-error">{{ errorMessage }}</p>
    <p v-else-if="statusMessage" class="form-success">{{ statusMessage }}</p>

    <div v-if="sites.length" class="follow-import__grid">
      <div
        v-for="site in sites"
        :key="site.key"
        class="follow-import__site"
      >
        <div class="follow-import__site-head">
          <strong>{{ site.label }}</strong>
          <button
            type="button"
            class="btn btn--primary"
            :data-test="`import-${site.key}`"
            :disabled="busySite === site.key || getSelectedKinds(site.key).length === 0"
            @click="onImport(site.key)"
          >
            {{ busySite === site.key ? "提交中..." : "导入" }}
          </button>
        </div>
        <div class="follow-import__kinds">
          <label
            v-for="kind in FOLLOW_KINDS"
            :key="kind.key"
            class="tokens__permission-item"
          >
            <input
              type="checkbox"
              :checked="isKindChecked(site.key, kind.key)"
              @change="toggleKind(site.key, kind.key, $event.target.checked)"
            />
            <span>{{ kind.label }}</span>
          </label>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { reactive, ref, watch } from "vue";
import { importFollows } from "../api/subscriptions.js";

const FOLLOW_KINDS = [
  { key: "authors", label: "关注作者" },
  { key: "favorites", label: "默认收藏夹" },
  { key: "collections", label: "关注合集" },
];

const props = defineProps({
  sites: {
    type: Array,
    default: () => [],
  },
});

const emit = defineEmits(["imported"]);

const selectedBySite = reactive({});
const busySite = ref("");
const errorMessage = ref("");
const statusMessage = ref("");

watch(
  () => props.sites,
  (sites) => {
    for (const site of sites || []) {
      if (!selectedBySite[site.key]) {
        selectedBySite[site.key] = FOLLOW_KINDS.map((k) => k.key);
      }
    }
  },
  { immediate: true },
);

function isKindChecked(siteKey, kindKey) {
  const list = selectedBySite[siteKey] || [];
  return list.includes(kindKey);
}

function toggleKind(siteKey, kindKey, checked) {
  const current = new Set(selectedBySite[siteKey] || []);
  if (checked) {
    current.add(kindKey);
  } else {
    current.delete(kindKey);
  }
  selectedBySite[siteKey] = FOLLOW_KINDS.map((k) => k.key).filter((k) => current.has(k));
}

function getSelectedKinds(siteKey) {
  return selectedBySite[siteKey] || [];
}

async function onImport(siteKey) {
  const kinds = getSelectedKinds(siteKey);
  if (!kinds.length || busySite.value) {
    return;
  }
  busySite.value = siteKey;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await importFollows(siteKey, kinds);
    statusMessage.value = `已提交导入任务 #${res?.job_id ?? ""}`;
    emit("imported", res?.job_id);
  } catch (err) {
    errorMessage.value = err?.message || "导入失败";
  } finally {
    busySite.value = "";
  }
}
</script>

<style scoped>
.follow-import {
  padding: var(--space-4);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.follow-import__header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.follow-import__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: var(--space-3);
}

.follow-import__site {
  padding: var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-soft);
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.follow-import__site-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.follow-import__kinds {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
}
</style>
