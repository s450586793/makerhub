import { reactive } from "vue";
import { fetchMe } from "../api/auth.js";

export const sessionState = reactive({
  loaded: false,
  authenticated: false,
  username: "",
  displayName: "",
  version: "",
});

export async function loadSession(force = false) {
  if (sessionState.loaded && !force) {
    return sessionState;
  }
  const data = await fetchMe();
  sessionState.loaded = true;
  sessionState.authenticated = Boolean(data?.authenticated);
  sessionState.username = data?.username || "";
  sessionState.displayName = data?.display_name || "";
  sessionState.version = data?.version || "";
  return sessionState;
}

export function clearSession() {
  sessionState.loaded = false;
  sessionState.authenticated = false;
  sessionState.username = "";
  sessionState.displayName = "";
  sessionState.version = "";
}
