<template>
  <section class="home-page">
    <PageToolbar title="首页" />
    <AttentionPanel />
    <div v-if="items.length === 0 && !error" class="surface empty-state">
      <p>暂无待处理事项</p>
    </div>
  </section>
</template>

<script setup>
import PageToolbar from "../components/PageToolbar.vue";
import AttentionPanel from "../components/verification/AttentionPanel.vue";
import { useAttention } from "../stores/attention.js";

const { items, error } = useAttention();
</script>

<style scoped>
.home-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
</style>
