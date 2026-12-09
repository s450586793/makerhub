<template>
  <div class="accounts-section">
    <p v-if="loading" class="form-hint">正在加载线上账号...</p>
    <p v-else-if="errorMessage" class="form-error">{{ errorMessage }}</p>
    <div v-else class="accounts-section__list">
      <SiteAccountCard
        v-for="site in sites"
        :key="site.key"
        :account="site"
        @changed="onSiteChanged"
      />
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from "vue";
import { listAccounts } from "../../api/accounts.js";
import SiteAccountCard from "../../components/accounts/SiteAccountCard.vue";
import { describeError } from "../../components/common/errorCopy.js";

const sites = ref([]);
const loading = ref(true);
const errorMessage = ref("");

onMounted(async () => {
  loading.value = true;
  errorMessage.value = "";
  try {
    const data = await listAccounts();
    sites.value = Array.isArray(data?.sites) ? data.sites : [];
  } catch (err) {
    const copy = describeError(err?.code);
    errorMessage.value = `${copy.reason}：${copy.action}`;
  } finally {
    loading.value = false;
  }
});

function onSiteChanged(updated) {
  if (!updated?.key) {
    return;
  }
  sites.value = sites.value.map((item) =>
    item.key === updated.key ? updated : item,
  );
}
</script>

<style scoped>
.accounts-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.accounts-section__list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
</style>
