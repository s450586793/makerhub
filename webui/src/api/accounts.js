import { apiRequest } from "./client.js";

export const listAccounts = () => apiRequest("/api/accounts");

export const saveProxy = (site, proxy) =>
  apiRequest(`/api/accounts/${site}/proxy`, {
    method: "PUT",
    body: { proxy },
  });

export const testProxy = (site, proxy) =>
  apiRequest(`/api/accounts/${site}/proxy/test`, {
    method: "POST",
    body: { proxy },
  });

export const openLogin = (site) =>
  apiRequest(`/api/accounts/${site}/login`, { method: "POST" });

export const checkAccount = (site) =>
  apiRequest(`/api/accounts/${site}/check`, { method: "POST" });

export const unlinkAccount = (site) =>
  apiRequest(`/api/accounts/${site}`, { method: "DELETE" });
