<template>
  <div class="tokens__section">
    <div class="tokens__header">
      <p class="form-hint">用于移动端快捷指令或自动化脚本访问接口。</p>
      <button
        type="button"
        class="btn btn--primary tokens__create"
        @click="toggleForm"
      >
        {{ formOpen ? "取消" : "生成 Token" }}
      </button>
    </div>

    <form v-if="formOpen" class="tokens__form" @submit.prevent="onCreateToken">
      <div class="form-grid">
        <label class="form-field">
          <span class="form-field__label">名称</span>
          <input
            v-model.trim="tokenName"
            name="token-name"
            type="text"
            placeholder="例如：ios / 自动化脚本"
            required
          />
        </label>
        <label class="form-field">
          <span class="form-field__label">有效期</span>
          <select v-model="expiresDays" aria-label="Token 有效期">
            <option :value="null">永久</option>
            <option :value="30">30 天</option>
            <option :value="90">90 天</option>
            <option :value="365">365 天</option>
          </select>
        </label>
      </div>

      <div class="form-field">
        <span class="form-field__label">权限</span>
        <div class="tokens__permissions">
          <label
            v-for="perm in permissions"
            :key="perm.key"
            class="tokens__permission-item"
          >
            <input
              v-model="selectedPermissions"
              type="checkbox"
              :value="perm.key"
            />
            <span>{{ perm.label }}</span>
          </label>
        </div>
      </div>

      <div class="form-actions">
        <button class="btn btn--primary" type="submit" :disabled="creating">
          {{ creating ? "生成中..." : "确认生成" }}
        </button>
      </div>
    </form>

    <div v-if="createdToken" class="tokens__secret">
      <p class="tokens__secret-title">新 Token（仅显示一次，关闭后不可再查看）</p>
      <div class="tokens__secret-row">
        <code class="tokens__secret-code">{{ createdToken }}</code>
        <div class="form-actions">
          <button type="button" class="btn" @click="copyToken">
            {{ copied ? "已复制" : "复制" }}
          </button>
          <button
            type="button"
            class="btn btn--primary tokens__dismiss"
            @click="dismissSecret"
          >
            关闭
          </button>
        </div>
      </div>
    </div>

    <p v-if="error" class="form-error">{{ error }}</p>

    <div class="tokens__table-wrap">
      <table v-if="tokens.length" class="table">
        <thead>
          <tr>
            <th>名称</th>
            <th>前缀</th>
            <th>权限</th>
            <th>状态</th>
            <th>创建时间</th>
            <th>最后使用</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in tokens" :key="item.id">
            <td><strong>{{ item.name }}</strong></td>
            <td>
              <code class="tokens__prefix">
                {{ item.token_prefix ? `${item.token_prefix}...` : "-" }}
              </code>
            </td>
            <td>
              <div class="tokens__perm-list">
                <span
                  v-for="perm in item.permissions || []"
                  :key="perm"
                  class="tokens__perm-tag"
                >
                  {{ permissionLabel(perm) }}
                </span>
              </div>
            </td>
            <td>
              <span :class="['tokens__status', `tokens__status--${item.status || 'active'}`]">
                {{ statusLabel(item.status) }}
              </span>
            </td>
            <td>{{ formatTime(item.created_at) }}</td>
            <td>{{ formatTime(item.last_used_at) }}</td>
            <td>
              <button
                type="button"
                class="btn btn--danger tokens__revoke"
                :disabled="item.status === 'revoked' || revokingId === item.id"
                @click="onRevokeToken(item)"
              >
                撤销
              </button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="empty-state">
        <p>当前还没有 Token。</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import {
  createToken,
  listPermissions,
  listTokens,
  revokeToken,
} from "../../api/auth.js";
import { formatDateTime } from "../../utils/time.js";

const STATUS_LABELS = {
  active: "有效",
  revoked: "已撤销",
  expired: "已过期",
};

const tokens = ref([]);
const permissions = ref([]);
const formOpen = ref(false);
const tokenName = ref("");
const selectedPermissions = ref(["archive_write"]);
const expiresDays = ref(null);
const createdToken = ref("");
const copied = ref(false);
const creating = ref(false);
const revokingId = ref(null);
const error = ref("");

const permissionMap = computed(() => {
  const map = new Map();
  for (const perm of permissions.value) {
    map.set(perm.key, perm.label);
  }
  return map;
});

function permissionLabel(key) {
  return permissionMap.value.get(key) || key;
}

function statusLabel(status) {
  return STATUS_LABELS[status] || status || "-";
}

function formatTime(iso) {
  return formatDateTime(iso) || "-";
}

function toggleForm() {
  error.value = "";
  formOpen.value = !formOpen.value;
  if (formOpen.value) {
    tokenName.value = "";
    selectedPermissions.value = ["archive_write"];
    expiresDays.value = null;
  }
}

function dismissSecret() {
  createdToken.value = "";
  copied.value = false;
}

async function copyToken() {
  if (!createdToken.value) return;
  try {
    await navigator.clipboard?.writeText(createdToken.value);
    copied.value = true;
  } catch (err) {
    error.value = err?.message || "复制失败";
  }
}

async function onCreateToken() {
  error.value = "";
  if (!tokenName.value) {
    error.value = "请输入 Token 名称。";
    return;
  }
  if (!selectedPermissions.value.length) {
    error.value = "请至少选择一项权限。";
    return;
  }

  creating.value = true;
  try {
    const res = await createToken({
      name: tokenName.value,
      permissions: [...selectedPermissions.value],
      expires_days: expiresDays.value,
    });
    createdToken.value = res?.token || "";
    copied.value = false;
    if (res?.item) {
      tokens.value = [res.item, ...tokens.value];
    }
    formOpen.value = false;
  } catch (err) {
    error.value = err?.message || "创建 Token 失败";
  } finally {
    creating.value = false;
  }
}

async function onRevokeToken(item) {
  if (
    typeof window !== "undefined" &&
    !window.confirm("撤销后使用该 Token 的快捷指令将失效，确定撤销？")
  ) {
    return;
  }
  error.value = "";
  revokingId.value = item.id;
  try {
    await revokeToken(item.id);
    item.status = "revoked";
  } catch (err) {
    error.value = err?.message || "撤销 Token 失败";
  } finally {
    revokingId.value = null;
  }
}

onMounted(async () => {
  try {
    const [tokensRes, permsRes] = await Promise.all([
      listTokens(),
      listPermissions(),
    ]);
    tokens.value = tokensRes?.items || [];
    permissions.value = permsRes?.items || [];
  } catch (err) {
    error.value = err?.message || "加载访问凭证失败";
  }
});
</script>
