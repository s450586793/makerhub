<template>
  <div class="login-page">
    <section class="login-card surface">
      <header class="login-card__header">
        <div class="login-card__brand">
          <Boxes :size="20" class="app-brand__icon" aria-hidden="true" />
          <strong>makerhub</strong>
        </div>
        <h1>登录</h1>
        <p class="login-card__subtitle">真实归档数据工作台</p>
      </header>

      <form class="login-form" @submit.prevent="onSubmit">
        <label class="login-field">
          <span>用户名</span>
          <input
            v-model.trim="username"
            type="text"
            autocomplete="username"
            placeholder="admin"
          />
        </label>

        <label class="login-field">
          <span>密码</span>
          <input
            v-model="password"
            type="password"
            autocomplete="current-password"
            placeholder="请输入密码"
          />
        </label>

        <p v-if="errorMessage" class="login-form__error" role="alert">
          {{ errorMessage }}
        </p>

        <button class="btn btn--primary login-form__submit" type="submit" :disabled="submitting">
          {{ submitting ? "登录中..." : "登录" }}
        </button>
      </form>
    </section>
  </div>
</template>

<script setup>
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Boxes } from "@lucide/vue";
import { login } from "../api/auth.js";
import { loadSession } from "../stores/session.js";
import { safeNext } from "../router.js";

const route = useRoute();
const router = useRouter();

const username = ref("admin");
const password = ref("");
const errorMessage = ref("");
const submitting = ref(false);

async function onSubmit() {
  submitting.value = true;
  errorMessage.value = "";
  try {
    await login(username.value, password.value);
    await loadSession(true);
    await router.replace(safeNext(route.query?.next));
  } catch (err) {
    if (err?.code === "login_rate_limited" && err?.detail?.retry_after_s !== undefined) {
      errorMessage.value = `登录失败次数过多，请 ${err.detail.retry_after_s} 秒后再试。`;
    } else {
      errorMessage.value = err?.message || "登录失败，请稍后重试。";
    }
  } finally {
    submitting.value = false;
  }
}
</script>
