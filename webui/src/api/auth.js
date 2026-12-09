import { apiRequest } from "./client.js";

export function login(username, password) {
  return apiRequest("/api/auth/login", {
    method: "POST",
    body: { username, password },
    redirectOn401: false,
  });
}

export function logout() {
  return apiRequest("/api/auth/logout", {
    method: "POST",
  });
}

export function fetchMe() {
  return apiRequest("/api/auth/me", {
    redirectOn401: false,
  });
}

export function changePassword(currentPassword, newPassword) {
  return apiRequest("/api/auth/password", {
    method: "POST",
    body: {
      current_password: currentPassword,
      new_password: newPassword,
    },
  });
}

export function listTokens() {
  return apiRequest("/api/auth/tokens");
}

export function createToken({ name, permissions, expires_days }) {
  return apiRequest("/api/auth/tokens", {
    method: "POST",
    body: { name, permissions, expires_days },
  });
}

export function revokeToken(id) {
  return apiRequest(`/api/auth/tokens/${id}`, {
    method: "DELETE",
  });
}

export function listPermissions() {
  return apiRequest("/api/auth/permissions");
}
