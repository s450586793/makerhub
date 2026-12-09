<template>
  <div class="cron-field">
    <div class="cron-field__controls">
      <select
        class="cron-field__preset"
        :value="selectedPreset"
        aria-label="Cron 预设"
        @change="onPresetChange"
      >
        <option
          v-for="preset in CRON_PRESETS"
          :key="preset.value"
          :value="preset.value"
        >
          {{ preset.label }}
        </option>
        <option value="__custom__">自定义</option>
      </select>
      <input
        class="cron-field__input"
        type="text"
        :value="modelValue"
        :placeholder="placeholder"
        aria-label="Cron 表达式"
        @input="onInput"
      />
    </div>
    <span class="form-hint">{{ summary }}</span>
  </div>
</template>

<script setup>
import { computed } from "vue";

const CRON_PRESETS = [
  { label: "每 6 小时", value: "0 */6 * * *" },
  { label: "每天 03:00", value: "0 3 * * *" },
  { label: "每周一 03:00", value: "0 3 * * 1" },
];

const props = defineProps({
  modelValue: {
    type: String,
    default: "0 */6 * * *",
  },
  placeholder: {
    type: String,
    default: "0 */6 * * *",
  },
});

const emit = defineEmits(["update:modelValue"]);

const selectedPreset = computed(() => {
  const matched = CRON_PRESETS.find((item) => item.value === props.modelValue);
  return matched ? matched.value : "__custom__";
});

const summary = computed(() => {
  const matched = CRON_PRESETS.find((item) => item.value === props.modelValue);
  if (matched) {
    return `预设：${matched.label}（${matched.value}）`;
  }
  return props.modelValue ? `自定义：${props.modelValue}` : "请输入 5 段式 Cron 表达式";
});

function onPresetChange(event) {
  const value = event.target.value;
  if (value !== "__custom__") {
    emit("update:modelValue", value);
  }
}

function onInput(event) {
  emit("update:modelValue", event.target.value);
}
</script>

<style scoped>
.cron-field {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}

.cron-field__controls {
  display: grid;
  grid-template-columns: 140px minmax(0, 1fr);
  gap: var(--space-2);
}

.cron-field__input {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

@media (max-width: 640px) {
  .cron-field__controls {
    grid-template-columns: 1fr;
  }
}
</style>
