<template>
  <div class="login-shell">
    <!-- 左侧：品牌视觉与核心能力展示 -->
    <aside class="login-hero">
      <div class="hero-glow hero-glow--top" aria-hidden="true" />
      <div class="hero-glow hero-glow--bottom" aria-hidden="true" />
      <div class="hero-grid-bg" aria-hidden="true" />

      <div class="hero-content">
        <div class="hero-brand">
          <AmIcon name="brand" :size="38" />
          <div>
            <div class="hero-brand-name">AutoMind</div>
            <div class="hero-brand-tag">ENTERPRISE AUTOMOTIVE AI</div>
          </div>
        </div>

        <h1 class="hero-title">
          企业级汽车业务
          <br />
          <span class="hero-title-accent">全链路智能中枢</span>
        </h1>
        <p class="hero-desc">
          连接拍卖成交、库存处置、过户交割、售后理赔与企业制度知识库，让每一次业务判断都有据可依、高效协同。
        </p>

        <div class="hero-features">
          <div v-for="feat in HERO_FEATURES" :key="feat.title" class="hero-feat-card">
            <div class="hero-feat-icon">
              <AmIcon :name="feat.icon" :size="17" />
            </div>
            <div>
              <div class="hero-feat-title">{{ feat.title }}</div>
              <div class="hero-feat-desc">{{ feat.desc }}</div>
            </div>
          </div>
        </div>
      </div>

      <div class="hero-footer">
        <span>多租户数据隔离 · 权限分级管控 · 操作全程可审计</span>
      </div>
    </aside>

    <!-- 右侧：登录卡片 -->
    <main class="login-main">
      <div class="login-card-wrap">
        <el-card shadow="never" class="login-card">
          <div class="login-brand">
            <div class="mobile-brand-row">
              <AmIcon name="brand" :size="30" />
              <span class="brand-badge">AutoMind</span>
            </div>
            <h2>欢迎登录工作台</h2>
            <p class="subtitle">拍卖、车况、售后知识一站式查询与办理</p>
          </div>

          <el-alert
            v-if="isPilotEnv"
            type="info"
            :closable="false"
            show-icon
            class="mb-4"
            title="试点环境：当前展示为模拟业务数据，请勿录入真实客户隐私信息。"
          />

          <el-alert
            v-if="scopeStore.revocationBanner"
            type="warning"
            show-icon
            class="mb-4"
            data-testid="login-banner"
            :title="scopeStore.revocationBanner"
            @close="scopeStore.setRevocationBanner(null)"
          />

          <el-alert
            v-if="lockCountdownSeconds > 0"
            type="error"
            :closable="false"
            show-icon
            class="mb-4"
            data-testid="lockout-alert"
            :title="`连续输入错误次数过多，账号已临时锁定，请 ${lockCountdownSeconds} 秒后再试。`"
          />

          <el-alert
            v-else-if="errorMessage"
            type="error"
            :closable="false"
            show-icon
            class="mb-4"
            data-testid="login-error"
            :title="errorMessage"
          />

          <el-form
            label-position="top"
            :disabled="loading || lockCountdownSeconds > 0"
            @submit.prevent="handleSubmit"
          >
            <el-form-item label="企业邮箱">
              <el-input
                v-model="email"
                type="email"
                size="large"
                autocomplete="username"
                placeholder="请输入企业邮箱"
                data-testid="login-email"
                @keyup.enter="handleSubmit"
              />
            </el-form-item>

            <el-form-item label="登录密码">
              <el-input
                v-model="password"
                type="password"
                size="large"
                show-password
                autocomplete="current-password"
                placeholder="请输入密码"
                data-testid="login-password"
                @keyup.enter="handleSubmit"
              />
            </el-form-item>

            <el-button
              type="primary"
              native-type="submit"
              size="large"
              :loading="loading"
              :disabled="lockCountdownSeconds > 0"
              class="submit-btn"
              data-testid="login-submit"
            >
              {{ lockCountdownSeconds > 0 ? `请稍候 (${lockCountdownSeconds}s)` : "登录" }}
            </el-button>

            <el-button
              v-if="oidcConfig?.enabled"
              plain
              size="large"
              :loading="oidcLoading"
              class="sso-btn"
              data-testid="oidc-login-btn"
              @click="handleOidcLogin"
            >
              {{ oidcConfig.display_name || "企业单点登录" }}
            </el-button>
          </el-form>

          <el-collapse v-if="isPilotEnv" class="demo-accounts">
            <el-collapse-item title="试点体验账号快捷登录" name="demo">
              <div class="demo-grid">
                <button
                  v-for="acct in demoAccounts"
                  :key="acct.email"
                  type="button"
                  class="demo-account-card"
                  :class="{ 'is-selected': email === acct.email }"
                  @click="fillDemo(acct.email)"
                >
                  <span class="demo-role">{{ acct.role }}</span>
                  <span class="demo-group">{{ acct.group }}</span>
                </button>
              </div>
            </el-collapse-item>
          </el-collapse>
        </el-card>
      </div>
    </main>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { onMounted, onUnmounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import AmIcon, { type AmIconName } from "@/components/AmIcon.vue";
import { fetchOidcConfig, login, startOidcAuthorize, submitOidcCallback } from "@/api/auth";
import { ApiRequestError, type OidcConfigData } from "@/api/types";
import { useScopeStore } from "@/stores/scope";
import { hydrateWorkspaceContext } from "@/stores/sessionBootstrap";
import { formatApiErrorMessage } from "@/utils/errors";

const isPilotEnv = import.meta.env.VITE_APP_ENV !== "production";
const pilotDemoPassword = import.meta.env.VITE_DEMO_PASSWORD || "DemoPass!2026";

const HERO_FEATURES: ReadonlyArray<{ icon: AmIconName; title: string; desc: string }> = [
  {
    icon: "sparkles",
    title: "跨模块 AI 编排",
    desc: "自然语言识别 VIN 与业务目标，协同库存、交割与售后流程",
  },
  {
    icon: "book-open",
    title: "权威制度溯源",
    desc: "智能问答精准锚定最新生效制度与页码原文，杜绝越权引用",
  },
  {
    icon: "gauge",
    title: "经营全景驾驶舱",
    desc: "实时下钻拍卖成交率、库龄健康度、理赔与算力成本趋势",
  },
  {
    icon: "shield-check",
    title: "全链路合规审计",
    desc: "集团与业务线权限严格隔离，关键调价与工单审批留痕可控",
  },
];

const router = useRouter();
const route = useRoute();
const scopeStore = useScopeStore();

const email = ref("");
const password = ref("");
const loading = ref(false);
const oidcLoading = ref(false);
const oidcConfig = ref<OidcConfigData | null>(null);
const errorMessage = ref<string | null>(null);
const lockCountdownSeconds = ref(0);
let countdownTimer: ReturnType<typeof setInterval> | null = null;

const demoAccounts = [
  { role: "资料管理员", group: "星辰集团", email: "operator_a1@automind.demo" },
  { role: "业务分析员", group: "星辰集团", email: "analyst_a1_1@automind.demo" },
  { role: "业务线管理员", group: "星辰集团", email: "padmin_a1@automind.demo" },
  { role: "集团所有者", group: "星辰集团", email: "owner_a@automind.demo" },
  { role: "合规审计员", group: "星辰集团", email: "auditor_a1@automind.demo" },
  { role: "业务分析员", group: "华南集团", email: "analyst_b1@automind.demo" },
];

function fillDemo(demoEmail: string): void {
  email.value = demoEmail;
  password.value = pilotDemoPassword;
  errorMessage.value = null;
  ElMessage.success({ message: "已填充体验账号与密码，点击「登录」即可进入", duration: 2000 });
}

function stopCountdown(): void {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function startLockCountdown(lockedUntilIso: string): void {
  stopCountdown();
  const targetMs = Date.parse(lockedUntilIso);
  if (Number.isNaN(targetMs)) {
    lockCountdownSeconds.value = 60;
  } else {
    lockCountdownSeconds.value = Math.max(1, Math.ceil((targetMs - Date.now()) / 1000));
  }
  countdownTimer = setInterval(() => {
    if (lockCountdownSeconds.value <= 1) {
      lockCountdownSeconds.value = 0;
      stopCountdown();
    } else {
      lockCountdownSeconds.value -= 1;
    }
  }, 1000);
}

async function handleSubmit(): Promise<void> {
  if (loading.value || lockCountdownSeconds.value > 0) {
    return;
  }
  const trimmedEmail = email.value.trim();
  if (!trimmedEmail || !password.value) {
    errorMessage.value = "请输入企业邮箱和登录密码。";
    return;
  }

  loading.value = true;
  errorMessage.value = null;
  scopeStore.setRevocationBanner(null);

  try {
    const tokenData = await login({
      email: trimmedEmail,
      password: password.value,
    });
    scopeStore.setAuthTokens(tokenData.access_token, tokenData.csrf_token, tokenData.user);
    await hydrateWorkspaceContext();

    const redirectTarget =
      typeof route.query.redirect === "string" && route.query.redirect.startsWith("/")
        ? route.query.redirect
        : "/workspace";
    await router.replace(redirectTarget);
  } catch (err) {
    if (err instanceof ApiRequestError && err.code === "ACCOUNT_LOCKED") {
      const lockedUntil =
        err.details && typeof err.details.locked_until === "string"
          ? err.details.locked_until
          : "";
      startLockCountdown(lockedUntil);
    } else {
      errorMessage.value = formatApiErrorMessage(err, "登录失败，请核对邮箱和密码");
    }
  } finally {
    loading.value = false;
  }
}

async function handleOidcLogin(): Promise<void> {
  if (oidcLoading.value || loading.value) {
    return;
  }
  oidcLoading.value = true;
  errorMessage.value = null;
  try {
    const res = await startOidcAuthorize();
    window.location.assign(res.authorization_url);
  } catch (err) {
    errorMessage.value = formatApiErrorMessage(err, "无法启动企业单点登录");
    oidcLoading.value = false;
  }
}

async function handleOidcCallbackIfPresent(): Promise<boolean> {
  const code = typeof route.query.code === "string" ? route.query.code : "";
  const state = typeof route.query.state === "string" ? route.query.state : "";
  if (!code || !state) {
    return false;
  }
  loading.value = true;
  errorMessage.value = null;
  try {
    const tokenData = await submitOidcCallback({ state, code });
    scopeStore.setAuthTokens(tokenData.access_token, tokenData.csrf_token, tokenData.user);
    await hydrateWorkspaceContext();
    await router.replace("/workspace");
    return true;
  } catch (err) {
    errorMessage.value = formatApiErrorMessage(err, "企业单点登录验证失败");
    return false;
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  if (scopeStore.isAuthenticated) {
    void router.replace("/workspace");
    return;
  }
  void (async () => {
    const handled = await handleOidcCallbackIfPresent();
    if (!handled) {
      try {
        oidcConfig.value = await fetchOidcConfig();
      } catch {
        oidcConfig.value = null;
      }
    }
  })();
});

onUnmounted(() => {
  stopCountdown();
});
</script>

<style scoped>
.login-shell {
  min-height: 100vh;
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
  background: var(--am-bg);
}

.login-hero {
  position: relative;
  overflow: hidden;
  background: linear-gradient(155deg, #0b132b 0%, #132247 52%, #1a1b4b 100%);
  color: #f8fafc;
  padding: 44px 48px 32px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}

.hero-glow {
  position: absolute;
  border-radius: 50%;
  filter: blur(70px);
  pointer-events: none;
}

.hero-glow--top {
  width: 360px;
  height: 360px;
  top: -110px;
  right: -80px;
  background: rgba(37, 99, 235, 0.36);
}

.hero-glow--bottom {
  width: 300px;
  height: 300px;
  bottom: -90px;
  left: -60px;
  background: rgba(79, 70, 229, 0.28);
}

.hero-grid-bg {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(255, 255, 255, 0.035) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255, 255, 255, 0.035) 1px, transparent 1px);
  background-size: 36px 36px;
  mask-image: radial-gradient(circle at 35% 40%, black 25%, transparent 80%);
  pointer-events: none;
}

.hero-content {
  position: relative;
  z-index: 1;
  max-width: 540px;
  margin: auto 0;
}

.hero-brand {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 28px;
}

.hero-brand-name {
  font-size: 20px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #ffffff;
  line-height: 1.1;
}

.hero-brand-tag {
  font-size: 10.5px;
  letter-spacing: 0.14em;
  color: #93c5fd;
  margin-top: 2px;
}

.hero-title {
  margin: 0;
  font-size: clamp(28px, 3vw, 38px);
  font-weight: 800;
  line-height: 1.24;
  letter-spacing: -0.02em;
  color: #ffffff;
}

.hero-title-accent {
  background: linear-gradient(95deg, #60a5fa 0%, #a5b4fc 100%);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}

.hero-desc {
  margin: 14px 0 28px;
  font-size: 14.5px;
  line-height: 1.7;
  color: #cbd5e1;
}

.hero-features {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.hero-feat-card {
  padding: 14px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.11);
  backdrop-filter: blur(8px);
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.hero-feat-icon {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: rgba(59, 130, 246, 0.24);
  color: #93c5fd;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.hero-feat-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #f8fafc;
}

.hero-feat-desc {
  margin-top: 3px;
  font-size: 12px;
  line-height: 1.5;
  color: #94a3b8;
}

.hero-footer {
  position: relative;
  z-index: 1;
  font-size: 12px;
  color: #64748b;
  padding-top: 20px;
}

.login-main {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 28px 24px;
}

.login-card-wrap {
  width: 100%;
  max-width: 460px;
}

.login-card {
  border-radius: 18px;
  border: 1px solid var(--am-border);
  box-shadow: var(--am-shadow-float);
}

.login-card :deep(.el-card__body) {
  padding: 28px 30px;
}

.login-brand {
  margin-bottom: 20px;
}

.mobile-brand-row {
  display: none;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.brand-badge {
  display: inline-block;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--am-primary-soft);
  color: var(--am-primary);
  font-weight: 700;
  font-size: 12px;
}

.login-brand h2 {
  margin: 0;
  font-size: 22px;
  font-weight: 800;
  letter-spacing: -0.015em;
  color: var(--am-text-strong);
}

.subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--am-text-muted);
}

.submit-btn {
  width: 100%;
  margin-top: 6px;
  height: 42px;
  font-size: 14.5px;
  font-weight: 600;
}

.sso-btn {
  width: 100%;
  margin-top: 10px;
  margin-left: 0;
  height: 40px;
}

.demo-accounts {
  margin-top: 20px;
  border-top: 1px solid var(--am-border);
  border-bottom: none;
}

.demo-accounts :deep(.el-collapse-item__header) {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--am-text-muted);
  border-bottom: none;
}

.demo-accounts :deep(.el-collapse-item__wrap) {
  border-bottom: none;
}

.demo-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.demo-account-card {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface-muted);
  border-radius: 10px;
  padding: 8px 10px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
  transition: border-color 0.15s ease, background-color 0.15s ease, transform 0.12s ease;
}

.demo-account-card:hover {
  border-color: #93c5fd;
  background: var(--am-primary-soft);
  transform: translateY(-1px);
}

.demo-account-card.is-selected {
  border-color: var(--am-primary);
  background: var(--am-primary-soft);
}

.demo-role {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--am-text-strong);
}

.demo-group {
  font-size: 11px;
  color: var(--am-text-muted);
}

@media (max-width: 960px) {
  .login-shell {
    grid-template-columns: 1fr;
  }
  .login-hero {
    display: none;
  }
  .mobile-brand-row {
    display: inline-flex;
  }
}

@media (max-width: 480px) {
  .demo-grid {
    grid-template-columns: 1fr;
  }
  .login-card :deep(.el-card__body) {
    padding: 22px 18px;
  }
}
</style>
