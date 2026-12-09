import assert from "node:assert/strict";
import { test } from "node:test";
import { isAllowedUrl, headersWithBrowserAuth, isCloudflareResponse } from "../site.mjs";

const cn = { key: "cn", web_origin: "https://makerworld.com.cn", allowed_domains: ["makerworld.com.cn", "bambulab.cn"] };

test("allowed url respects site domains, scheme, port and userinfo", () => {
  assert.equal(isAllowedUrl("https://makerworld.com.cn/api/v1/x", cn), true);
  assert.equal(isAllowedUrl("https://makerworld.com/api/v1/x", cn), false);
  assert.equal(isAllowedUrl("http://makerworld.com.cn/", cn), false);
  assert.equal(isAllowedUrl("https://u:p@makerworld.com.cn/", cn), false);
  assert.equal(isAllowedUrl("https://makerworld.com.cn:8443/", cn), false);
});

test("browser auth token header only added for API paths", () => {
  const cookies = [{ name: "token", value: "T", domain: ".makerworld.com.cn" }];
  assert.equal(headersWithBrowserAuth({}, cookies, "https://makerworld.com.cn/api/v1/x").authorization, "Bearer T");
  assert.equal(headersWithBrowserAuth({}, cookies, "https://makerworld.com.cn/zh").authorization, undefined);
});

test("cloudflare detection by header and html markers", () => {
  assert.equal(isCloudflareResponse({ status_code: 403, content_type: "text/html", headers: { "cf-mitigated": "challenge" }, text: "<html>" }), true);
  assert.equal(isCloudflareResponse({ status_code: 200, content_type: "application/json", headers: {}, text: "{}" }), false);
});
