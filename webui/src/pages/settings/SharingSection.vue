<template>
  <div class="sharing-settings">
    <form class="sharing-settings__form" @submit.prevent="onSaveConfig">
      <div class="form-grid">
        <label class="form-field">
          <span class="form-field__label">公开访问地址</span>
          <input
            v-model.trim="config.public_base_url"
            data-test="sharing-public-url-input"
            type="url"
            placeholder="https://makerhub.example.com"
          />
        </label>
        <label class="form-field">
          <span class="form-field__label">默认有效期（天）</span>
          <input
            v-model.number="config.default_expires_days"
            data-test="sharing-expires-days-input"
            type="number"
            min="1"
            max="90"
          />
        </label>
      </div>

      <div class="sharing-settings__checks">
        <label class="sharing-settings__check">
          <input v-model="config.include_model_files" type="checkbox" />
          <span>默认包含模型文件</span>
        </label>
        <label class="sharing-settings__check">
          <input v-model="config.include_images" type="checkbox" />
          <span>默认包含预览图</span>
        </label>
        <label class="sharing-settings__check">
          <input v-model="config.include_attachments" type="checkbox" />
          <span>默认包含附件</span>
        </label>
        <label class="sharing-settings__check">
          <input v-model="config.include_comments" type="checkbox" />
          <span>默认包含评论</span>
        </label>
      </div>

      <div class="form-actions">
        <button
          type="button"
          class="btn btn--primary"
          data-test="save-sharing-config-btn"
          :disabled="busy"
          @click="onSaveConfig"
        >
          {{ saving ? "保存中..." : "保存配置" }}
        </button>
        <button
          type="button"
          class="btn"
          data-test="test-sharing-config-btn"
          :disabled="busy || !config.public_base_url"
          @click="onTestConfig"
        >
          {{ testing ? "检测中..." : "检测连通性" }}
        </button>
        <button
          type="button"
          class="btn"
          data-test="open-receive-share-btn"
          @click="receiveDialogOpen = true"
        >
          导入分享码
        </button>
      </div>
    </form>

    <p v-if="statusMessage" class="form-success" role="status">{{ statusMessage }}</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>

    <div class="sharing-settings__list-head">
      <h3 class="sharing-settings__subtitle">已分享列表（{{ shares.length }}）</h3>
      <button
        type="button"
        class="btn"
        data-test="cleanup-shares-btn"
        :disabled="busy"
        @click="onCleanupShares"
      >
        {{ cleaning ? "清理中..." : "清理过期" }}
      </button>
    </div>

    <div v-if="shares.length" class="sharing-settings__table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th>分享 ID</th>
            <th>模型</th>
            <th>文件数</th>
            <th>过期时间</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in shares" :key="item.id">
            <td><code>{{ item.id }}</code></td>
            <td>
              <span v-if="item.models?.length">
                {{ item.models.map((m) => m.title || "未命名").join("、") }}
              </span>
              <span v-else>{{ item.model_count ?? 0 }} 个模型</span>
            </td>
            <td>{{ item.file_count ?? 0 }}</td>
            <td>{{ item.expires_at || "-" }}</td>
            <td>{{ item.expired ? "已过期" : "有效" }}</td>
            <td class="sharing-settings__row-actions">
              <button
                v-if="item.share_code"
                type="button"
                class="btn"
                @click="onCopyCode(item.share_code)"
              >
                复制分享码
              </button>
              <button
                type="button"
                class="btn btn--danger"
                data-test="revoke-share-btn"
                :disabled="busy"
                @click="onRevokeShare(item.id)"
              >
                撤销
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="form-hint">暂无分享记录。</p>

    <ShareDialog
      :open="receiveDialogOpen"
      mode="receive"
      :model-keys="[]"
      @close="receiveDialogOpen = false"
      @imported="onShareImported"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import {
  cleanupExpiredShares,
  getSharingConfig,
  listShares,
  revokeShare,
  saveSharingConfig,
  testSharingConfig,
} from "../../api/sharing.js";
import ShareDialog from "../../components/sharing/ShareDialog.vue";

const config = reactive({
  public_base_url: "",
  default_expires_days: 7,
  include_images: true,
  include_model_files: true,
  model_file_types: ["3mf", "stl", "step", "obj"],
  include_attachments: true,
  attachment_file_types: ["pdf", "excel"],
  include_comments: false,
});

const shares = ref([]);
const saving = ref(false);
const testing = ref(false);
const cleaning = ref(false);
const revokingId = ref("");
const statusMessage = ref("");
const errorMessage = ref("");
const receiveDialogOpen = ref(false);

const busy = computed(
  () => saving.value || testing.value || cleaning.value || Boolean(revokingId.value),
);

function applyConfig(data) {
  if (!data || typeof data !== "object") return;
  config.public_base_url = data.public_base_url || "";
  config.default_expires_days = Number(data.default_expires_days) || 7;
  config.include_images = data.include_images ?? true;
  config.include_model_files = data.include_model_files ?? true;
  config.model_file_types = Array.isArray(data.model_file_types)
    ? [...data.model_file_types]
    : ["3mf", "stl", "step", "obj"];
  config.include_attachments = data.include_attachments ?? true;
  config.attachment_file_types = Array.isArray(data.attachment_file_types)
    ? [...data.attachment_file_types]
    : ["pdf", "excel"];
  config.include_comments = Boolean(data.include_comments);
}

async function loadAll() {
  try {
    const [cfgRes, sharesRes] = await Promise.all([
      getSharingConfig(),
      listShares(),
    ]);
    applyConfig(cfgRes);
    shares.value = Array.isArray(sharesRes?.items) ? sharesRes.items : [];
  } catch (err) {
    errorMessage.value = err?.message || "加载分享配置失败";
  }
}

async function onSaveConfig() {
  if (busy.value) return;
  saving.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const saved = await saveSharingConfig({
      public_base_url: config.public_base_url,
      default_expires_days: Number(config.default_expires_days) || 7,
      include_images: Boolean(config.include_images),
      include_model_files: Boolean(config.include_model_files),
      model_file_types: config.model_file_types,
      include_attachments: Boolean(config.include_attachments),
      attachment_file_types: config.attachment_file_types,
      include_comments: Boolean(config.include_comments),
    });
    applyConfig(saved);
    statusMessage.value = "分享配置已保存。";
  } catch (err) {
    errorMessage.value = err?.message || "保存分享配置失败";
  } finally {
    saving.value = false;
  }
}

async function onTestConfig() {
  if (busy.value || !config.public_base_url) return;
  testing.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await testSharingConfig({
      public_base_url: config.public_base_url,
    });
    statusMessage.value = res?.message || "公开访问地址可用。";
  } catch (err) {
    errorMessage.value = err?.message || "公开访问地址检测失败";
  } finally {
    testing.value = false;
  }
}

async function onRevokeShare(shareId) {
  if (busy.value) return;
  revokingId.value = shareId;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await revokeShare(shareId);
    shares.value = Array.isArray(res?.items) ? res.items : [];
    statusMessage.value = res?.message || "分享已撤销。";
  } catch (err) {
    errorMessage.value = err?.message || "撤销分享失败";
  } finally {
    revokingId.value = "";
  }
}

async function onCleanupShares() {
  if (busy.value) return;
  cleaning.value = true;
  errorMessage.value = "";
  statusMessage.value = "";
  try {
    const res = await cleanupExpiredShares();
    shares.value = Array.isArray(res?.items) ? res.items : [];
    const removed = Number(res?.removed_count ?? 0);
    statusMessage.value = `已清理 ${removed} 条过期或已撤销记录。`;
  } catch (err) {
    errorMessage.value = err?.message || "清理过期分享失败";
  } finally {
    cleaning.value = false;
  }
}

async function onCopyCode(code) {
  try {
    await navigator.clipboard?.writeText(code);
    statusMessage.value = "分享码已复制。";
  } catch {
    errorMessage.value = "复制分享码失败。";
  }
}

function onShareImported() {
  receiveDialogOpen.value = false;
  statusMessage.value = "分享模型导入成功。";
}

onMounted(loadAll);
</script>

<style scoped>
.sharing-settings {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sharing-settings__form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sharing-settings__checks {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 18px;
}

.sharing-settings__check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
}

.sharing-settings__list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.sharing-settings__subtitle {
  margin: 0;
  font-size: 15px;
}

.sharing-settings__table-wrap {
  overflow-x: auto;
}

.sharing-settings__row-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
