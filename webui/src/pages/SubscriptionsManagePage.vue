<template>
  <div class="subs-manage-page">
    <PageToolbar title="订阅管理">
      <button
        type="button"
        class="btn btn--primary"
        data-test="new-subscription"
        @click="openCreateDialog"
      >
        新建订阅
      </button>
      <button
        type="button"
        class="btn"
        data-test="open-defaults"
        @click="openDefaultsDialog"
      >
        默认设置
      </button>
      <RouterLink class="btn" to="/subscriptions">返回订阅库</RouterLink>
    </PageToolbar>

    <p v-if="actionError" class="form-error" data-test="action-error">{{ actionError }}</p>
    <p v-else-if="loadError" class="form-error">{{ loadError }}</p>

    <section class="surface subs-table-wrap">
      <table v-if="items.length" class="table subs-table">
        <thead>
          <tr>
            <th>名称</th>
            <th>类型</th>
            <th>站点</th>
            <th>cron</th>
            <th>状态</th>
            <th>已归档/发现</th>
            <th>下次运行</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.id">
            <td class="subs-table__name">
              <strong>{{ item.name }}</strong>
              <span v-if="item.url" class="subs-table__url">{{ item.url }}</span>
            </td>
            <td>{{ kindLabel(item.kind) }}</td>
            <td>{{ siteLabel(item.site) }}</td>
            <td class="subs-table__mono">{{ item.cron }}</td>
            <td>
              <span v-if="item.running" class="tokens__status">同步中</span>
              <span
                v-else-if="item.last_error && item.last_error.message"
                class="tokens__status tokens__status--revoked"
                :title="item.last_error.code"
              >
                {{ item.last_error.message }}
              </span>
              <span
                v-else-if="item.enabled"
                class="tokens__status tokens__status--active"
              >
                正常
              </span>
              <span v-else class="tokens__status">已停用</span>
            </td>
            <td class="subs-table__mono">
              {{ item.counts?.archived ?? 0 }}/{{ item.counts?.discovered ?? 0 }}
            </td>
            <td class="subs-table__time">
              {{ formatDateTime(item.next_run_at) || "—" }}
            </td>
            <td>
              <div class="subs-table__actions">
                <button
                  type="button"
                  class="btn subs-btn-sm"
                  :data-test="`sync-${item.id}`"
                  :disabled="busyId === item.id || item.running"
                  @click="onSync(item)"
                >
                  同步
                </button>
                <button
                  type="button"
                  class="btn subs-btn-sm"
                  :data-test="`edit-${item.id}`"
                  :disabled="busyId === item.id"
                  @click="openEditDialog(item)"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="btn subs-btn-sm"
                  :data-test="`toggle-${item.id}`"
                  :disabled="busyId === item.id"
                  @click="onToggleEnabled(item)"
                >
                  {{ item.enabled ? "停用" : "启用" }}
                </button>
                <button
                  type="button"
                  class="btn btn--danger subs-btn-sm"
                  :data-test="`delete-${item.id}`"
                  :disabled="busyId === item.id"
                  @click="confirmTarget = item"
                >
                  删除
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="subs-empty">
        <p class="form-hint">暂无订阅，点击「新建订阅」或从下方导入关注。</p>
      </div>
    </section>

    <FollowImportPanel :sites="sites" />

    <SubscriptionFormDialog
      :open="dialogOpen"
      :subscription="editingSubscription"
      :defaults="defaults"
      @saved="reload"
      @close="dialogOpen = false"
    />

    <div
      v-if="confirmTarget"
      class="sub-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="确认删除订阅"
      @click.self="confirmTarget = null"
    >
      <div class="surface sub-dialog__panel">
        <h2 class="sub-dialog__title">确认删除订阅</h2>
        <p class="form-hint">
          确定删除「{{ confirmTarget.name }}」？该操作会取消关联同步任务并移除订阅记录。
        </p>
        <div class="form-actions">
          <button
            type="button"
            class="btn btn--danger"
            data-test="confirm-delete"
            :disabled="busyId === confirmTarget.id"
            @click="onConfirmDelete"
          >
            确认删除
          </button>
          <button
            type="button"
            class="btn"
            :disabled="busyId === confirmTarget.id"
            @click="confirmTarget = null"
          >
            取消
          </button>
        </div>
      </div>
    </div>

    <div
      v-if="defaultsOpen"
      class="sub-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="订阅默认设置"
      @click.self="defaultsOpen = false"
    >
      <div class="surface sub-dialog__panel">
        <h2 class="sub-dialog__title">订阅默认设置</h2>
        <form class="settings-form" @submit.prevent="onSaveDefaults">
          <div class="form-field">
            <span class="form-field__label">默认同步周期 (Cron)</span>
            <CronField v-model="defaultsForm.cron" />
          </div>
          <label class="tokens__permission-item">
            <input v-model="defaultsForm.enabled" type="checkbox" />
            <span>新建订阅默认启用</span>
          </label>
          <label class="tokens__permission-item">
            <input v-model="defaultsForm.initialize_from_source" type="checkbox" />
            <span>新建订阅默认从源端初始化</span>
          </label>
          <p v-if="defaultsError" class="form-error">{{ defaultsError }}</p>
          <div class="form-actions">
            <button type="submit" class="btn btn--primary" :disabled="savingDefaults">
              {{ savingDefaults ? "保存中..." : "保存设置" }}
            </button>
            <button
              type="button"
              class="btn"
              :disabled="savingDefaults"
              @click="defaultsOpen = false"
            >
              取消
            </button>
          </div>
        </form>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted, reactive, ref } from "vue";
import PageToolbar from "../components/PageToolbar.vue";
import CronField from "../components/CronField.vue";
import SubscriptionFormDialog from "../components/SubscriptionFormDialog.vue";
import FollowImportPanel from "../components/FollowImportPanel.vue";
import {
  deleteSubscription,
  listSubscriptions,
  saveSubscriptionDefaults,
  syncSubscription,
  updateSubscription,
} from "../api/subscriptions.js";
import { subscribeEvents } from "../stores/events.js";
import { formatDateTime } from "../utils/time.js";

const KIND_LABELS = {
  author: "作者",
  favorites: "收藏夹",
  collection: "合集",
};

const items = ref([]);
const sites = ref([]);
const defaults = ref({
  cron: "0 */6 * * *",
  enabled: true,
  initialize_from_source: true,
});
const loadError = ref("");
const actionError = ref("");
const busyId = ref(null);

const dialogOpen = ref(false);
const editingSubscription = ref(null);
const confirmTarget = ref(null);

const defaultsOpen = ref(false);
const savingDefaults = ref(false);
const defaultsError = ref("");
const defaultsForm = reactive({
  cron: "0 */6 * * *",
  enabled: true,
  initialize_from_source: true,
});

let unsubscribe = null;

function kindLabel(kind) {
  return KIND_LABELS[kind] || kind || "—";
}

function siteLabel(siteKey) {
  const matched = sites.value.find((s) => s.key === siteKey);
  return matched ? matched.label : siteKey || "—";
}

async function reload() {
  loadError.value = "";
  try {
    const res = await listSubscriptions();
    items.value = Array.isArray(res?.items) ? res.items : [];
    sites.value = Array.isArray(res?.sites) ? res.sites : [];
    if (res?.defaults) {
      defaults.value = res.defaults;
    }
  } catch (err) {
    loadError.value = err?.message || "加载订阅失败";
  }
}

function openCreateDialog() {
  editingSubscription.value = null;
  dialogOpen.value = true;
}

function openEditDialog(item) {
  editingSubscription.value = item;
  dialogOpen.value = true;
}

function openDefaultsDialog() {
  defaultsError.value = "";
  defaultsForm.cron = defaults.value?.cron || "0 */6 * * *";
  defaultsForm.enabled = defaults.value?.enabled ?? true;
  defaultsForm.initialize_from_source = defaults.value?.initialize_from_source ?? true;
  defaultsOpen.value = true;
}

async function onSaveDefaults() {
  savingDefaults.value = true;
  defaultsError.value = "";
  try {
    const saved = await saveSubscriptionDefaults({
      cron: defaultsForm.cron,
      enabled: defaultsForm.enabled,
      initialize_from_source: defaultsForm.initialize_from_source,
    });
    defaults.value = saved;
    defaultsOpen.value = false;
  } catch (err) {
    defaultsError.value =
      err?.code === "invalid_cron"
        ? "cron 无效或间隔小于 30 分钟"
        : err?.message || "保存默认设置失败";
  } finally {
    savingDefaults.value = false;
  }
}

async function onSync(item) {
  busyId.value = item.id;
  actionError.value = "";
  try {
    await syncSubscription(item.id);
    item.running = true;
  } catch (err) {
    actionError.value = err?.message || "触发同步失败";
  } finally {
    busyId.value = null;
  }
}

async function onToggleEnabled(item) {
  busyId.value = item.id;
  actionError.value = "";
  try {
    await updateSubscription(item.id, {
      name: item.name,
      cron: item.cron,
      enabled: !item.enabled,
      url: item.url,
    });
    await reload();
  } catch (err) {
    actionError.value = err?.message || "更新状态失败";
  } finally {
    busyId.value = null;
  }
}

async function onConfirmDelete() {
  if (!confirmTarget.value) {
    return;
  }
  const targetId = confirmTarget.value.id;
  busyId.value = targetId;
  actionError.value = "";
  try {
    await deleteSubscription(targetId);
    confirmTarget.value = null;
    await reload();
  } catch (err) {
    actionError.value = err?.message || "删除订阅失败";
  } finally {
    busyId.value = null;
  }
}

onMounted(() => {
  reload();
  unsubscribe = subscribeEvents(["subscriptions"], reload);
});

onUnmounted(() => {
  if (unsubscribe) {
    unsubscribe();
    unsubscribe = null;
  }
});
</script>

<style scoped>
.subs-manage-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.subs-table-wrap {
  width: 100%;
  overflow-x: auto;
}

.subs-table__name {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 180px;
}

.subs-table__url {
  font-size: var(--text-xs);
  color: var(--muted);
  word-break: break-all;
}

.subs-table__mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: var(--text-xs);
  white-space: nowrap;
}

.subs-table__time {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  font-size: var(--text-xs);
  color: var(--muted);
}

.subs-table__actions {
  display: flex;
  align-items: center;
  gap: var(--space-1);
  flex-wrap: nowrap;
}

.subs-btn-sm {
  min-height: 28px;
  padding: 0 var(--space-2);
  font-size: var(--text-xs);
}

.subs-empty {
  padding: var(--space-6);
  text-align: center;
}

.sub-dialog {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-4);
  background: rgba(0, 0, 0, 0.56);
}

.sub-dialog__panel {
  width: 100%;
  max-width: 440px;
  padding: var(--space-5);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.sub-dialog__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
}
</style>
