import { BridgeFailure } from "./errors.mjs";
import { isCloudflareResponse } from "./site.mjs";

function isAuthTokenCookie(cookie) {
  return ["token", "access_token", "accesstoken"].includes(
    String(cookie?.name || "").trim().toLowerCase(),
  );
}

export function hasSessionCookie(cookies, site, pathname = "/") {
  let webHost = "";
  try {
    webHost = new URL(String(site?.web_origin || "")).hostname.toLowerCase();
  } catch {
    return false;
  }
  if (!webHost) return false;
  const nowSeconds = Date.now() / 1000;
  return (Array.isArray(cookies) ? cookies : []).some((cookie) => {
    const cookiePath = cookie?.path === undefined ? "/" : cookie.path;
    return isAuthTokenCookie(cookie)
      && String(cookie?.value || "").trim()
      && String(cookie?.domain || "").trim().toLowerCase().replace(/^\.+/, "") === webHost
      && (cookie.expires === undefined || cookie.expires === -1 || (
        typeof cookie.expires === "number" && Number.isFinite(cookie.expires) && cookie.expires > nowSeconds
      ))
      && typeof cookiePath === "string" && cookiePath.startsWith("/")
      && (pathname === cookiePath || pathname.startsWith(cookiePath.endsWith("/") ? cookiePath : `${cookiePath}/`));
  });
}

export async function readAuthenticationState(context, page, site) {
  const html = await page.content().catch(() => "");
  if (html && isCloudflareResponse({ status_code: 200, content_type: "text/html", headers: {}, text: html })) {
    throw new BridgeFailure("cloudflare_challenge", { stage: "action", reason: "cloudflare_challenge" });
  }
  try {
    const current = new URL(page.url());
    if (current.origin !== site?.web_origin || /^\/api\/sign-in\/ticket\/?$/i.test(current.pathname)) {
      return { authenticated: false, reason: "auth_required" };
    }
    const state = await page.evaluate(() => {
      const visible = (element) => {
        const style = getComputedStyle(element);
        const box = element.getBoundingClientRect();
        return style.display !== "none" && style.visibility !== "hidden" && style.opacity !== "0"
          && box.width > 0 && box.height > 0;
      };
      return {
        loaded: Boolean(document.body) && document.readyState === "complete",
        login_visible: [...document.querySelectorAll("button, a, [role='button']")].some((element) => (
          visible(element) && /^(?:登录|登入|登錄|log\s*in|sign\s*in)$/i.test(
            String(element.innerText || element.textContent || "").replace(/\s+/g, " ").trim(),
          )
        )),
      };
    });
    const cookies = await context.cookies();
    if (!state.loaded || state.login_visible || !hasSessionCookie(cookies, site, current.pathname)) {
      return { authenticated: false, reason: "auth_required" };
    }
    return { authenticated: true, reason: "ready" };
  } catch (error) {
    if (error instanceof BridgeFailure) throw error;
    return { authenticated: false, reason: "auth_required" };
  }
}
