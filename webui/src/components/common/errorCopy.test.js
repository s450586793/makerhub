import { describe, it, expect } from "vitest";
import { describeError, gateStateLabel } from "./errorCopy.js";

describe("errorCopy", () => {
  it("proxy and network errors are never described as service unavailable", () => {
    expect(describeError("proxy_error").reason).toBe("代理连接失败");
    expect(describeError("network_error").reason).toBe("网络请求失败或超时");
    expect(describeError("browser_unavailable").reason).toBe(
      "CloakBrowser 服务无法连接",
    );
  });

  it("unknown code falls back", () => {
    expect(describeError(undefined)).toEqual({
      reason: "未知错误",
      action: "查看日志",
    });
  });

  it("gate labels", () => {
    expect(gateStateLabel("auth_expired")).toBe("登录过期");
  });
});
