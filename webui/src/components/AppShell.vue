<template>
  <div class="app-shell">
    <aside class="app-sidebar">
      <div class="app-sidebar__brand">
        <RouterLink class="app-brand" to="/">
          <Boxes :size="20" class="app-brand__icon" aria-hidden="true" />
          <span class="app-brand__text">
            <strong>makerhub</strong>
            <small>归档工作台</small>
          </span>
        </RouterLink>
      </div>

      <nav class="app-nav" aria-label="主导航">
        <RouterLink
          v-for="item in NAV_ITEMS"
          :key="item.name"
          class="app-nav__item"
          :to="item.to"
          exact-active-class="is-active"
        >
          <component :is="iconMap[item.icon]" :size="18" aria-hidden="true" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>
    </aside>

    <div class="app-main">
      <header class="app-topbar">
        <UserMenu
          :username="sessionState.username"
          :display-name="sessionState.displayName"
          :version="sessionState.version"
          @logout="onLogout"
        />
      </header>

      <main class="app-content">
        <RouterView />
      </main>
    </div>
  </div>
</template>

<script setup>
import { onMounted } from "vue";
import { RouterLink, RouterView, useRouter } from "vue-router";
import { Boxes, FolderOpen, House, ListTodo, RefreshCw, Rss, ScrollText, Settings } from "@lucide/vue";
import { NAV_ITEMS } from "../navigation.js";
import { logout } from "../api/auth.js";
import { clearSession, sessionState } from "../stores/session.js";
import { syncThemeFromServer } from "../stores/theme.js";
import UserMenu from "./UserMenu.vue";

const router = useRouter();

const iconMap = {
  House,
  Boxes,
  Rss,
  RefreshCw,
  ListTodo,
  FolderOpen,
  Settings,
  ScrollText,
};

async function onLogout() {
  try {
    await logout();
  } finally {
    clearSession();
    await router.push("/login");
  }
}

onMounted(() => {
  void syncThemeFromServer();
});
</script>
