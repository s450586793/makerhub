<template>
  <div ref="rootRef" class="user-menu">
    <button
      class="user-menu__avatar"
      type="button"
      :title="`${shownName} · 账号菜单`"
      :aria-label="`${shownName}，账号菜单`"
      aria-haspopup="menu"
      :aria-expanded="String(open)"
      @click.stop="toggleMenu"
    >
      {{ avatarText }}
    </button>

    <div v-if="open" class="user-menu__panel" role="menu" aria-label="账号菜单" @click.stop>
      <div class="user-menu__header">
        <span class="user-menu__badge" aria-hidden="true">{{ avatarText }}</span>
        <div class="user-menu__identity">
          <strong>{{ shownName }}</strong>
          <small>{{ username || "admin" }}</small>
        </div>
      </div>

      <div class="user-menu__section">
        <div class="user-menu__label">主题</div>
        <ThemeSegment :model-value="themePreference" @update:model-value="onThemeChange" />
      </div>

      <div class="user-menu__meta">
        <span>版本</span>
        <strong>{{ version || "v1" }}</strong>
      </div>

      <div class="user-menu__footer">
        <button class="user-menu__logout" type="button" @click="onLogout">
          <LogOut :size="16" aria-hidden="true" />
          <span>退出登录</span>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { LogOut } from "@lucide/vue";
import ThemeSegment from "./ThemeSegment.vue";
import { applyTheme, getStoredThemePreference } from "../stores/theme.js";
import { saveUiSettings } from "../api/system.js";

const props = defineProps({
  username: {
    type: String,
    default: "",
  },
  displayName: {
    type: String,
    default: "",
  },
  version: {
    type: String,
    default: "",
  },
});

const emit = defineEmits(["logout"]);

const open = ref(false);
const rootRef = ref(null);
const themePreference = ref(getStoredThemePreference());

const shownName = computed(() => props.displayName || props.username || "admin");
const avatarText = computed(() => shownName.value.trim().charAt(0).toUpperCase() || "A");

function toggleMenu() {
  open.value = !open.value;
}

function onThemeChange(value) {
  const { preference } = applyTheme(value);
  themePreference.value = preference;
  Promise.resolve(saveUiSettings({ theme: preference })).catch(() => {});
}

function onLogout() {
  open.value = false;
  emit("logout");
}

function onDocumentClick(event) {
  if (!rootRef.value?.contains(event.target)) {
    open.value = false;
  }
}

function onDocumentKeydown(event) {
  if (event.key === "Escape" && open.value) {
    open.value = false;
  }
}

onMounted(() => {
  document.addEventListener("click", onDocumentClick);
  document.addEventListener("keydown", onDocumentKeydown);
});

onBeforeUnmount(() => {
  document.removeEventListener("click", onDocumentClick);
  document.removeEventListener("keydown", onDocumentKeydown);
});
</script>
