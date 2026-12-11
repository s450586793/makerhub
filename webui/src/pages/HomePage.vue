<template>
  <section class="home-page">
    <PageToolbar title="首页">
      <button
        type="button"
        class="btn"
        :disabled="loading"
        data-test="home-refresh"
        @click="reloadAll"
      >
        {{ loading ? "刷新中…" : "刷新状态" }}
      </button>
    </PageToolbar>

    <div class="dashboard-grid" aria-label="系统状态卡片">
      <article class="surface stat-card" data-test="card-models">
        <div class="stat-card__head">
          <span class="stat-card__label">模型库</span>
          <span v-if="stats.missing3mf > 0" class="stat-pill is-warn">
            缺失 3MF {{ stats.missing3mf }}
          </span>
          <span v-else class="stat-pill is-ok">3MF 完整</span>
        </div>
        <div class="stat-card__value">{{ formatCount(stats.modelsTotal) }}</div>
        <div class="stat-card__meta">已归档模型总数</div>
        <div class="stat-card__actions">
          <RouterLink class="btn btn--primary" to="/models">浏览模型库</RouterLink>
          <RouterLink v-if="stats.missing3mf > 0" class="btn" to="/tasks">处理缺失</RouterLink>
        </div>
      </article>

      <article class="surface stat-card" data-test="card-subscriptions">
        <div class="stat-card__head">
          <span class="stat-card__label">订阅同步</span>
          <span v-if="stats.subErrors > 0" class="stat-pill is-warn">
            异常 {{ stats.subErrors }}
          </span>
          <span v-else class="stat-pill is-ok">正常</span>
        </div>
        <div class="stat-card__value">
          {{ formatCount(stats.subEnabled) }}
          <span class="stat-card__sub">/ {{ formatCount(stats.subTotal) }}</span>
        </div>
        <div class="stat-card__meta">已启用订阅来源</div>
        <div class="stat-card__actions">
          <RouterLink class="btn btn--primary" to="/subscriptions">查看订阅</RouterLink>
          <RouterLink class="btn" to="/subscriptions/manage">订阅管理</RouterLink>
        </div>
      </article>

      <article class="surface stat-card" data-test="card-jobs">
        <div class="stat-card__head">
          <span class="stat-card__label">任务队列</span>
          <span v-if="stats.jobsBlocked + stats.jobsFailed > 0" class="stat-pill is-warn">
            阻塞 {{ stats.jobsBlocked }} · 失败 {{ stats.jobsFailed }}
          </span>
          <span v-else class="stat-pill is-ok">畅通</span>
        </div>
        <div class="stat-card__value">{{ formatCount(stats.jobsActive) }}</div>
        <div class="stat-card__meta">
          运行中 {{ formatCount(stats.jobsRunning) }} · 排队 {{ formatCount(stats.jobsQueued) }}
        </div>
        <div class="stat-card__actions">
          <RouterLink class="btn btn--primary" to="/tasks">归档任务</RouterLink>
          <RouterLink class="btn" to="/refresh">源端刷新</RouterLink>
        </div>
      </article>

      <article class="surface stat-card stat-card--sites" data-test="card-sites">
        <div class="stat-card__head">
          <span class="stat-card__label">站点与门禁状态</span>
          <RouterLink class="stat-card__link" to="/settings">账号设置</RouterLink>
        </div>

        <div v-if="accounts.length === 0" class="stat-card__meta">
          {{ loading ? "正在加载站点状态…" : "暂无站点信息" }}
        </div>

        <div v-else class="site-status-list">
          <div
            v-for="acc in accounts"
            :key="acc.key"
            class="site-status-row"
            :data-test="`site-row-${acc.key}`"
          >
            <div class="site-status-row__info">
              <div class="site-status-row__title">
                <strong>{{ acc.label }}</strong>
                <span class="site-status-row__user">
                  {{ acc.account?.display_name || acc.account?.user_id || "未登录" }}
                </span>
              </div>
              <div class="site-status-row__gates">
                <GateBadge kind="browse" :gate="acc.gates?.browse" />
                <GateBadge kind="three_mf" :gate="acc.gates?.three_mf" />
              </div>
            </div>

            <div class="site-status-row__actions">
              <button
                type="button"
                class="btn"
                :disabled="checkingSite === acc.key"
                :data-test="`site-check-${acc.key}`"
                @click="onCheckSite(acc.key)"
              >
                {{ checkingSite === acc.key ? "检测中…" : "检测" }}
              </button>
              <button
                v-if="acc.viewer_url"
                type="button"
                class="btn"
                :class="{ 'btn--primary': siteNeedsAction(acc) }"
                :data-test="`site-modal-${acc.key}`"
                @click="openSiteViewerModal(acc)"
              >
                {{ siteNeedsAction(acc) ? "弹窗处理" : "弹窗打开 CB" }}
              </button>
              <a
                v-if="acc.viewer_url"
                class="btn"
                :href="viewerEndpoint(acc.key)"
                target="_blank"
                rel="noopener noreferrer"
                :data-test="`site-jump-${acc.key}`"
              >
                跳转 CB
              </a>
            </div>
          </div>
        </div>
      </article>
    </div>

    <section class="surface home-attention" aria-label="需要人工处理">
      <header class="home-attention__header">
        <div>
          <h2 class="home-attention__title">需要你处理</h2>
          <p class="home-attention__subtitle">
            需要人工过盾、登录或完成验证的站点操作将显示在这里，点击可弹窗处理或跳转 CloakBrowser。
          </p>
        </div>
      </header>

      <p v-if="error" class="form-status is-error" role="alert">
        {{ error }}
      </p>

      <div v-if="items.length > 0" class="attention-action-list">
        <article
          v-for="item in items"
          :key="item.key"
          class="attention-action-item"
          :data-test="`attention-item-${item.key}`"
        >
          <div class="attention-action-item__main">
            <div class="attention-action-item__title-row">
              <strong>{{ item.site_label || item.site }}</strong>
              <span class="stat-pill" :class="itemPillClass(item)">
                {{ itemBadgeText(item) }}
              </span>
            </div>
            <p class="attention-action-item__desc">{{ itemDescription(item) }}</p>
          </div>

          <div class="attention-action-item__actions">
            <template v-if="item.card === 'viewer'">
              <button
                type="button"
                class="btn btn--primary"
                :data-test="`attention-modal-${item.key}`"
                @click="openAttentionModal(item)"
              >
                弹窗打开 CB
              </button>
              <a
                v-if="item.viewer_path"
                class="btn"
                :href="item.viewer_path"
                target="_blank"
                rel="noopener noreferrer"
                :data-test="`attention-jump-${item.key}`"
              >
                跳转 CB 浏览器
              </a>
              <button
                type="button"
                class="btn"
                :disabled="recheckingKey === item.key"
                :data-test="`attention-recheck-${item.key}`"
                @click="onRecheckItem(item)"
              >
                {{ recheckingKey === item.key ? "复测中…" : "立即复测" }}
              </button>
            </template>

            <template v-else-if="item.card === 'captcha'">
              <button
                type="button"
                class="btn btn--primary"
                :data-test="`attention-modal-${item.key}`"
                @click="openAttentionModal(item)"
              >
                弹窗完成验证
              </button>
            </template>
          </div>
        </article>
      </div>

      <div v-else-if="!error" class="empty-state" data-test="attention-empty">
        <p>暂无待处理事项</p>
      </div>
    </section>

    <div
      v-if="modalItem"
      class="home-modal-backdrop"
      role="dialog"
      aria-modal="true"
      :aria-label="`${modalItem.site_label || modalItem.site} 人工处理`"
      data-test="action-modal"
      @click.self="closeModal"
    >
      <div class="surface home-modal">
        <header class="home-modal__header">
          <h3 class="home-modal__title">
            {{ modalItem.site_label || modalItem.site }} · 人工处理
          </h3>
          <div class="home-modal__header-actions">
            <button
              v-if="modalItem.card === 'viewer'"
              type="button"
              class="btn btn--primary"
              :disabled="recheckingKey === modalItem.key"
              data-test="modal-recheck"
              @click="onRecheckItem(modalItem, true)"
            >
              {{ recheckingKey === modalItem.key ? "复测中…" : "完成并复测" }}
            </button>
            <a
              v-if="modalItem.card === 'viewer' && modalItem.viewer_path"
              class="btn"
              :href="modalItem.viewer_path"
              target="_blank"
              rel="noopener noreferrer"
            >
              新窗口打开 CB
            </a>
            <button
              type="button"
              class="btn"
              data-test="modal-close"
              @click="closeModal"
            >
              关闭
            </button>
          </div>
        </header>

        <div class="home-modal__body">
          <VerificationCaptchaCard
            v-if="modalItem.card === 'captcha'"
            :item="modalItem"
            @resolved="onModalResolved"
          />
          <VerificationViewerCard
            v-else
            :item="modalItem"
            @resolved="onModalResolved"
          />
        </div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { onMounted, reactive, ref } from "vue";
import PageToolbar from "../components/PageToolbar.vue";
import GateBadge from "../components/accounts/GateBadge.vue";
import VerificationCaptchaCard from "../components/verification/VerificationCaptchaCard.vue";
import VerificationViewerCard from "../components/verification/VerificationViewerCard.vue";
import { checkAccount, listAccounts } from "../api/accounts.js";
import { listMissing3mf } from "../api/archive.js";
import { apiRequest } from "../api/client.js";
import { getJobCounts } from "../api/jobs.js";
import { listModels } from "../api/library.js";
import { listSubscriptions } from "../api/subscriptions.js";
import { useAttention } from "../stores/attention.js";

const { items, error, refresh: refreshAttention } = useAttention();

const loading = ref(false);
const checkingSite = ref("");
const recheckingKey = ref("");
const accounts = ref([]);
const modalItem = ref(null);

const stats = reactive({
  modelsTotal: null,
  missing3mf: 0,
  subTotal: null,
  subEnabled: null,
  subErrors: 0,
  jobsRunning: 0,
  jobsQueued: 0,
  jobsBlocked: 0,
  jobsFailed: 0,
  jobsActive: 0,
});

function formatCount(val) {
  return typeof val === "number" ? val.toLocaleString("zh-CN") : "--";
}

function viewerEndpoint(site) {
  return `/api/verification/${encodeURIComponent(site)}/viewer`;
}

function siteNeedsAction(acc) {
  const b = acc?.gates?.browse?.state;
  const t = acc?.gates?.three_mf?.state;
  const isBad = (st) => st && st !== "ok" && st !== "unknown";
  return isBad(b) || isBad(t);
}

async function loadDashboard() {
  loading.value = true;
  try {
    const [accRes, modelsRes, missingRes, subsRes, jobsRes] = await Promise.allSettled([
      listAccounts(),
      listModels({ page: 1, page_size: 1 }),
      listMissing3mf({ limit: 1 }),
      listSubscriptions(),
      getJobCounts(),
    ]);

    if (accRes.status === "fulfilled") {
      accounts.value = Array.isArray(accRes.value?.sites) ? accRes.value.sites : [];
    }
    if (modelsRes.status === "fulfilled") {
      stats.modelsTotal = Number(modelsRes.value?.total ?? 0);
    }
    if (missingRes.status === "fulfilled") {
      const mVal = missingRes.value;
      stats.missing3mf = Number(
        mVal?.total ?? (Array.isArray(mVal?.items) ? mVal.items.length : 0),
      );
    }
    if (subsRes.status === "fulfilled") {
      const subs = Array.isArray(subsRes.value?.items) ? subsRes.value.items : [];
      stats.subTotal = subs.length;
      stats.subEnabled = subs.filter((s) => s.enabled).length;
      stats.subErrors = subs.filter((s) => Boolean(s.last_error)).length;
    }
    if (jobsRes.status === "fulfilled") {
      const c = jobsRes.value?.counts || {};
      stats.jobsRunning = Number(c.running || 0);
      stats.jobsQueued = Number(c.queued || 0);
      stats.jobsBlocked = Number(c.blocked || 0);
      stats.jobsFailed = Number(c.failed || 0);
      stats.jobsActive = stats.jobsRunning + stats.jobsQueued;
    }
  } finally {
    loading.value = false;
  }
}

async function reloadAll() {
  await Promise.all([loadDashboard(), refreshAttention()]);
}

async function onCheckSite(site) {
  checkingSite.value = site;
  try {
    await checkAccount(site);
    await reloadAll();
  } finally {
    checkingSite.value = "";
  }
}

function openAttentionModal(item) {
  modalItem.value = item;
}

function openSiteViewerModal(acc) {
  modalItem.value = {
    key: `${acc.key}:manual`,
    site: acc.key,
    site_label: acc.label,
    card: "viewer",
    state: acc.gates?.browse?.state === "blocked" ? "cloudflare_challenge" : "auth_expired",
    viewer_path: viewerEndpoint(acc.key),
    embeddable: true,
  };
}

function closeModal() {
  modalItem.value = null;
}

async function onModalResolved() {
  closeModal();
  await reloadAll();
}

async function onRecheckItem(item, closeOnCall = false) {
  recheckingKey.value = item.key;
  try {
    await apiRequest(`/api/verification/${encodeURIComponent(item.site)}/recheck`, {
      method: "POST",
    });
    if (closeOnCall) {
      closeModal();
    }
    await reloadAll();
  } finally {
    recheckingKey.value = "";
  }
}

function itemPillClass(item) {
  if (item.card === "info" && item.state === "rechecking") {
    return "is-info";
  }
  return "is-warn";
}

function itemBadgeText(item) {
  const map = {
    cloudflare_challenge: "Cloudflare 验证",
    auth_expired: "登录已过期",
    verification_required: "需要 3MF 验证",
    rate_limited: "请求限流",
    rechecking: "正在复测",
  };
  return map[item.state] || "需要处理";
}

function itemDescription(item) {
  if (item.card === "captcha") {
    return `${item.site_label} 下载 3MF 需要完成一次 MakerWorld 官方人机验证，点击「弹窗完成验证」即可直接处理。`;
  }
  if (item.state === "cloudflare_challenge") {
    return `${item.site_label} 遇到 Cloudflare 人机盾，点击「弹窗打开 CB」或「跳转 CB 浏览器」完成后点击立即复测。`;
  }
  if (item.state === "auth_expired") {
    return `${item.site_label} 登录态已失效，请在 CloakBrowser 窗口重新登录后复测。`;
  }
  if (item.state === "verification_required") {
    return `${item.site_label} 需要到 MakerWorld 官网任一模型页完成一次下载验证，完成后系统自动恢复。`;
  }
  if (item.state === "rate_limited") {
    return `${item.site_label} 触发临时限流，系统将在冷却后自动复测。`;
  }
  if (item.state === "rechecking") {
    return `${item.site_label} 正在自动复测站点状态…`;
  }
  return `请处理 ${item.site_label || item.site} 的异常状态。`;
}

onMounted(() => {
  void loadDashboard();
});
</script>

<style scoped>
.home-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.dashboard-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-4);
}

.stat-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-4);
}

.stat-card--sites {
  grid-column: 1 / -1;
}

.stat-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.stat-card__label {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-muted);
}

.stat-card__link {
  font-size: var(--text-sm);
  color: var(--accent, #059669);
  text-decoration: none;
}

.stat-card__value {
  font-size: 1.75rem;
  font-weight: 700;
  line-height: 1.2;
  color: var(--text);
}

.stat-card__sub {
  font-size: var(--text-base);
  font-weight: 500;
  color: var(--text-muted);
}

.stat-card__meta {
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.stat-card__actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: auto;
  padding-top: var(--space-2);
}

.stat-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.75rem;
  font-weight: 600;
}

.stat-pill.is-ok {
  background: rgba(16, 185, 129, 0.14);
  color: #059669;
}

.stat-pill.is-warn {
  background: rgba(245, 158, 11, 0.16);
  color: #b45309;
}

.stat-pill.is-info {
  background: rgba(59, 130, 246, 0.14);
  color: #2563eb;
}

.site-status-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-3);
  margin-top: var(--space-1);
}

.site-status-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md, 8px);
  background: var(--surface-muted, var(--surface));
}

.site-status-row__info {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.site-status-row__title {
  display: flex;
  align-items: baseline;
  gap: var(--space-2);
}

.site-status-row__user {
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.site-status-row__gates {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.site-status-row__actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.home-attention {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
}

.home-attention__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
}

.home-attention__subtitle {
  margin: 4px 0 0;
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.attention-action-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.attention-action-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md, 8px);
}

.attention-action-item__main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 240px;
  flex: 1;
}

.attention-action-item__title-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.attention-action-item__desc {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.attention-action-item__actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.home-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-4);
  background: rgba(15, 23, 42, 0.6);
}

.home-modal {
  width: min(1040px, 100%);
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: var(--space-4);
  gap: var(--space-3);
}

.home-modal__header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.home-modal__title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
}

.home-modal__header-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.home-modal__body {
  overflow-y: auto;
}

@media (max-width: 960px) {
  .dashboard-grid {
    grid-template-columns: 1fr;
  }
  .site-status-list {
    grid-template-columns: 1fr;
  }
}
</style>
