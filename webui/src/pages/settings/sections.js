import ThemeSection from "./ThemeSection.vue";
import PasswordSection from "./PasswordSection.vue";
import TokensSection from "./TokensSection.vue";
import AccountsSection from "./AccountsSection.vue";
import MobileImportSection from "./MobileImportSection.vue";
import SharingSection from "./SharingSection.vue";

export const SETTINGS_SECTIONS = [
  { id: "theme", title: "整体显示模式", component: ThemeSection },
  { id: "accounts", title: "线上账号", component: AccountsSection },
  { id: "password", title: "修改登录密码", component: PasswordSection },
  { id: "tokens", title: "访问凭证管理", component: TokensSection },
  { id: "mobile-import", title: "移动端导入 Token", component: MobileImportSection },
  { id: "sharing", title: "模型分享配置与已分享列表", component: SharingSection },
];
