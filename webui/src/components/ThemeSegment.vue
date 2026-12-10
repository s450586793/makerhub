<template>
  <div class="theme-segment" role="group" aria-label="主题切换">
    <button
      v-for="option in options"
      :key="option.value"
      type="button"
      :class="['theme-segment__btn', modelValue === option.value && 'is-active']"
      :aria-pressed="String(modelValue === option.value)"
      @click="emit('update:modelValue', option.value)"
    >
      {{ option.label }}
    </button>
  </div>
</template>

<script setup>
defineProps({
  modelValue: {
    type: String,
    default: "auto",
  },
});

const emit = defineEmits(["update:modelValue"]);

const options = [
  { value: "light", label: "浅色" },
  { value: "dark", label: "深色" },
  { value: "auto", label: "自动" },
];
</script>
