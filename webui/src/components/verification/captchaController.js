import { apiRequest } from "../../api/client.js";

export const RETRY_DELAYS_MS = [15000, 30000, 60000];

const defaultRequest = (method, path, body) => apiRequest(path, { method, body });

const defaultIsVisible = () =>
  typeof document === "undefined" || document.visibilityState === "visible";

const defaultOnVisible = (cb) => {
  if (typeof document === "undefined") return () => {};
  document.addEventListener("visibilitychange", cb);
  return () => document.removeEventListener("visibilitychange", cb);
};

/**
 * 创建站点验证码会话控制器，负责自动取题、过期刷新、失败退避与完成去重。
 */
export function createCaptchaController({
  site,
  request = defaultRequest,
  onChange = () => {},
  schedule = setTimeout,
  unschedule = clearTimeout,
  now = Date.now,
  isVisible = defaultIsVisible,
  onVisible = defaultOnVisible,
} = {}) {
  let stopped = false;
  let epoch = 0;
  let timer = null;
  let unsubscribeVisible = null;
  let pendingEnsure = false;
  let ensurePromise = null;
  let retryIndex = 0;
  const submitted = new Set();

  function clearTimer() {
    if (timer !== null) {
      unschedule(timer);
      timer = null;
    }
  }

  function scheduleEnsure(delayMs) {
    clearTimer();
    if (stopped) return;
    timer = schedule(() => {
      timer = null;
      triggerEnsure();
    }, Math.max(0, delayMs));
  }

  function triggerEnsure() {
    if (stopped) return Promise.resolve();
    if (!isVisible()) {
      pendingEnsure = true;
      return Promise.resolve();
    }
    pendingEnsure = false;
    return ensure();
  }

  function parseRetryDelay(state) {
    const backoff = RETRY_DELAYS_MS[Math.min(retryIndex, RETRY_DELAYS_MS.length - 1)];
    retryIndex += 1;
    if (state?.retry_after == null) return backoff;
    const retryAfterMs =
      typeof state.retry_after === "number"
        ? state.retry_after
        : Date.parse(state.retry_after);
    if (!Number.isFinite(retryAfterMs)) return backoff;
    return Math.max(backoff, retryAfterMs - now());
  }

  function cancelNotNeeded(error) {
    clearTimer();
    pendingEnsure = false;
    onChange({
      site,
      status: "cancelled",
      challenge: null,
      error_code: error?.code || "verification_not_needed",
      retry_after: null,
    });
  }

  function apply(state) {
    if (stopped || !state) return;
    clearTimer();
    pendingEnsure = false;
    onChange(state);

    switch (state.status) {
      case "challenge": {
        retryIndex = 0;
        const expiresAt = state.expires_at ? Date.parse(state.expires_at) : NaN;
        if (Number.isFinite(expiresAt) && expiresAt > now()) {
          scheduleEnsure(expiresAt - now());
        }
        break;
      }
      case "expired":
        retryIndex = 0;
        void triggerEnsure();
        break;
      case "failed":
        scheduleEnsure(parseRetryDelay(state));
        break;
      case "completed":
      case "cancelled":
        retryIndex = 0;
        break;
      default:
        break;
    }
  }

  async function ensure() {
    if (stopped) return;
    if (ensurePromise) return ensurePromise;

    const currentEpoch = epoch;
    const promise = (async () => {
      try {
        const state = await request("POST", `/api/verification/${site}/session`);
        if (stopped || currentEpoch !== epoch) return;
        apply(state);
      } catch (error) {
        if (stopped || currentEpoch !== epoch) return;
        if (error?.code === "verification_not_needed" || error?.status === 409) {
          cancelNotNeeded(error);
          return;
        }
        apply({
          site,
          status: "failed",
          challenge: null,
          error_code: error?.code || "network_error",
          retry_after: null,
        });
      } finally {
        if (ensurePromise === promise) {
          ensurePromise = null;
        }
      }
    })();

    ensurePromise = promise;
    return promise;
  }

  function start() {
    stopped = false;
    if (!unsubscribeVisible) {
      unsubscribeVisible = onVisible(() => {
        if (!stopped && pendingEnsure && isVisible()) {
          pendingEnsure = false;
          void ensure();
        }
      });
    }
    return triggerEnsure();
  }

  function stop() {
    stopped = true;
    epoch += 1;
    pendingEnsure = false;
    ensurePromise = null;
    clearTimer();
    if (unsubscribeVisible) {
      unsubscribeVisible();
      unsubscribeVisible = null;
    }
  }

  async function complete(challengeId, proof) {
    if (stopped || !challengeId || submitted.has(challengeId)) return;
    submitted.add(challengeId);
    clearTimer();
    const currentEpoch = epoch;
    try {
      const state = await request("POST", `/api/verification/${site}/session/complete`, {
        challenge_id: challengeId,
        proof,
      });
      if (stopped || currentEpoch !== epoch) return;
      apply(state);
    } catch (error) {
      if (stopped || currentEpoch !== epoch) return;
      if (error?.code === "verification_session_not_found" || error?.status === 404) {
        await ensure();
        return;
      }
      if (error?.code === "verification_not_needed" || error?.status === 409) {
        cancelNotNeeded(error);
        return;
      }
      apply({
        site,
        status: "failed",
        challenge: null,
        error_code: error?.code || "network_error",
        retry_after: null,
      });
    }
  }

  function applyEvent(payload) {
    if (stopped || !payload || payload.site !== site) return;
    apply(payload);
  }

  return { start, stop, complete, applyEvent };
}
