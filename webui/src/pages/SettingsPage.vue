<template>
  <div class="settings-page">
    <PageToolbar title="设置" />

    <div class="settings-sections">
      <section
        v-for="section in SETTINGS_SECTIONS"
        :id="section.id"
        :key="section.id"
        class="surface settings-section"
      >
        <h2 class="settings-section__title">{{ section.title }}</h2>
        <component :is="section.component" />
      </section>
    </div>
  </div>
</template>

<script setup>
import PageToolbar from "../components/PageToolbar.vue";
import { SETTINGS_SECTIONS } from "./settings/sections.js";
</script>
