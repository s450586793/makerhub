<template>
  <section class="home-page">
    <PageToolbar title="首页" />
    <AttentionPanel />
    <div class="surface empty-state">
      <p>暂无待处理事项</p>
    </div>
  </section>
</template>

<script setup>
import PageToolbar from "../components/PageToolbar.vue";
import AttentionPanel from "../components/verification/AttentionPanel.vue";
</script>

<style scoped>
.home-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
</style>
