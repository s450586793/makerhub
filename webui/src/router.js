import { createRouter, createWebHistory } from "vue-router";
import { loadSession, sessionState } from "./stores/session.js";

export function safeNext(value) {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) {
    return "/";
  }
  return value;
}

export const routes = [
  {
    path: "/login",
    name: "login",
    component: () => import("./pages/LoginPage.vue"),
    meta: { public: true, title: "登录 | makerhub" },
  },
  {
    path: "/",
    component: () => import("./components/AppShell.vue"),
    children: [
      {
        path: "",
        name: "home",
        component: () => import("./pages/HomePage.vue"),
        meta: { title: "首页 | makerhub" },
      },
      {
        path: "models",
        name: "models",
        component: () => import("./pages/ModelsPage.vue"),
        meta: { title: "模型库 | makerhub" },
      },
      {
        path: "models/:key(.*)",
        name: "model-detail",
        component: () => import("./pages/ModelDetailPage.vue"),
        meta: { title: "模型详情 | makerhub" },
      },
      {
        path: "subscriptions",
        name: "subscriptions",
        component: () => import("./pages/SourceLibraryPage.vue"),
        meta: { title: "订阅 | makerhub" },
      },
      {
        path: "subscriptions/manage",
        name: "subscriptions-manage",
        component: () => import("./pages/SubscriptionsManagePage.vue"),
        meta: { title: "订阅管理 | makerhub" },
      },
      {
        path: "subscriptions/sources/:id",
        name: "source-models",
        component: () => import("./pages/SourceModelsPage.vue"),
        meta: { title: "来源模型 | makerhub" },
      },
      {
        path: "refresh",
        name: "refresh",
        component: () => import("./pages/RefreshPage.vue"),
        meta: { title: "源端刷新 | makerhub" },
      },
      {
        path: "tasks",
        name: "tasks",
        component: () => import("./pages/TasksPage.vue"),
        meta: { title: "归档任务 | makerhub" },
      },
      {
        path: "organizer",
        name: "organizer",
        component: () => import("./pages/OrganizerPage.vue"),
        meta: { title: "本地整理 | makerhub" },
      },
      {
        path: "settings",
        name: "settings",
        component: () => import("./pages/SettingsPage.vue"),
        meta: { title: "设置 | makerhub" },
      },
      {
        path: "logs",
        name: "logs",
        component: () => import("./pages/LogsPage.vue"),
        meta: { title: "日志 | makerhub" },
      },
    ],
  },
];

export function createAppRouter(history = createWebHistory()) {
  const router = createRouter({
    history,
    routes,
  });

  router.beforeEach(async (to) => {
    try {
      await loadSession();
    } catch {
      // treat session fetch error as unauthenticated
    }

    const isPublic = Boolean(to.meta?.public);
    if (isPublic && sessionState.authenticated) {
      return safeNext(to.query?.next);
    }
    if (!isPublic && !sessionState.authenticated) {
      return { path: "/login", query: { next: to.fullPath } };
    }
    return true;
  });

  router.afterEach((to) => {
    if (typeof document !== "undefined") {
      document.title = to.meta?.title || "makerhub";
    }
  });

  return router;
}

export default createAppRouter();
