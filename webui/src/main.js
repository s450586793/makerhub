import { createApp } from "vue";
import App from "./App.vue";
import "./styles/tokens.css";
import "./styles/base.css";
import {
  applyTheme,
  getStoredThemePreference,
  startThemeObserver,
} from "./stores/theme.js";

applyTheme(getStoredThemePreference());
startThemeObserver();

createApp(App).mount("#app");
