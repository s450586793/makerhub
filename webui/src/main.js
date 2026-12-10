import { createApp } from "vue";
import App from "./App.vue";
import router from "./router.js";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/shell.css";
import "./styles/forms.css";
import {
  applyTheme,
  getStoredThemePreference,
  startThemeObserver,
} from "./stores/theme.js";

applyTheme(getStoredThemePreference());
startThemeObserver();

createApp(App).use(router).mount("#app");
