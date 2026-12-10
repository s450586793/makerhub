<template>
  <form class="settings-form" @submit.prevent="onSubmit">
    <div class="form-grid">
      <label class="form-field">
        <span class="form-field__label">当前密码</span>
        <input
          v-model="currentPassword"
          type="password"
          autocomplete="current-password"
          placeholder="当前密码"
        />
      </label>
      <label class="form-field">
        <span class="form-field__label">新密码</span>
        <input
          v-model="newPassword"
          type="password"
          autocomplete="new-password"
          placeholder="至少 12 位"
        />
      </label>
      <label class="form-field">
        <span class="form-field__label">确认新密码</span>
        <input
          v-model="confirmPassword"
          type="password"
          autocomplete="new-password"
          placeholder="再次输入新密码"
        />
      </label>
    </div>

    <p v-if="error" class="form-error">{{ error }}</p>

    <div class="form-actions">
      <button class="btn btn--primary" type="submit" :disabled="submitting">
        {{ submitting ? "更新中..." : "更新密码" }}
      </button>
    </div>
  </form>
</template>

<script setup>
import { ref } from "vue";
import { useRouter } from "vue-router";
import { changePassword } from "../../api/auth.js";
import { clearSession } from "../../stores/session.js";

const router = useRouter();

const currentPassword = ref("");
const newPassword = ref("");
const confirmPassword = ref("");
const error = ref("");
const submitting = ref(false);

async function onSubmit() {
  error.value = "";
  if (newPassword.value.length < 12) {
    error.value = "新密码至少 12 位。";
    return;
  }
  if (newPassword.value !== confirmPassword.value) {
    error.value = "两次输入的新密码不一致。";
    return;
  }

  submitting.value = true;
  try {
    await changePassword(currentPassword.value, newPassword.value);
    clearSession();
    await router.push("/login");
  } catch (err) {
    error.value = err?.message || "修改密码失败";
  } finally {
    submitting.value = false;
  }
}
</script>
