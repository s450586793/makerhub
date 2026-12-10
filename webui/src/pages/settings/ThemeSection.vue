<template>
  <div class="settings-form">
    <ThemeSegment
      :model-value="preference"
      @update:model-value="onThemeChange"
    />
    <p class="form-hint">“自动”会跟随你设备当前的浅色 / 深色模式。</p>
    <p v-if="error" class="form-error">{{ error }}</p>
  </div>
</template>

<script setup>
import { onMounted, ref } from "vue";
import ThemeSegment from "../../components/ThemeSegment.vue";
import { getUiSettings, saveUiSettings } from "../../api/system.js";
import { applyTheme, getStoredThemePreference } from "../../stores/theme.js";

const preference = ref(getStoredThemePreference());
const error = ref("");

onMounted(async () => {
  try {
    const data = await getUiSettings();
    const { preference: normalized } = applyTheme(data?.theme);
    preference.value = normalized;
  } catch (err) {
    error.value = err?.message || "加载主题设置失败";
  }
});

async function onThemeChange(value) {
  error.value = "";
  const { preference: normalized } = applyTheme(value);
  preference.value = normalized;
  try {
    await saveUiSettings({ theme: normalized });
  } catch (err) {
    error.value = err?.message || "保存主题设置失败";
  }
}
</script>
