import ThemeSection from "./ThemeSection.vue";
import PasswordSection from "./PasswordSection.vue";
import TokensSection from "./TokensSection.vue";
import AccountsSection from "./AccountsSection.vue";

export const SETTINGS_SECTIONS = [
  { id: "theme", title: "整体显示模式", component: ThemeSection },
  { id: "accounts", title: "线上账号", component: AccountsSection },
  { id: "password", title: "修改登录密码", component: PasswordSection },
  { id: "tokens", title: "访问凭证管理", component: TokensSection },
];
