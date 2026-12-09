<template>
  <header class="app-page-toolbar">
    <h1 class="app-page-toolbar__title">{{ title }}</h1>
    <div v-if="$slots.default" class="app-page-toolbar__actions">
      <slot />
    </div>
  </header>
</template>

<script setup>
defineProps({
  title: {
    type: String,
    required: true,
  },
});
</script>
