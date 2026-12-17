import { ElMessage } from "element-plus";
import { createRouter, createWebHistory, type RouteRecordRaw } from "vue-router";
import { useScopeStore } from "@/stores/scope";
import { initializeSessionOnce, setupScopeSecurityHooks } from "@/stores/sessionBootstrap";
import {
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_AUDIT_READ,
  PERM_PROJECT_DISPOSITION_READ,
  PERM_PROJECT_DELIVERY,
  PERM_PROJECT_KB_MANAGE,
  PERM_PROJECT_KB_READ,
  PERM_PROJECT_DOC_UPLOAD,
  PERM_PROJECT_MEMBER_READ,
  PERM_PROJECT_META_READ,
  PERM_PROJECT_QA_QUERY,
  PERM_TENANT_AUDIT_READ,
  PERM_TENANT_MEMBER_READ,
  type Permission,
} from "@/utils/permissions";

declare module "vue-router" {
  interface RouteMeta {
    requiresAuth?: boolean;
    anyPermissions?: readonly Permission[];
  }
}

const routes: RouteRecordRaw[] = [
  {
    path: "/login",
    name: "login",
    component: () => import("@/features/auth/LoginView.vue"),
    meta: { requiresAuth: false },
  },
  {
    path: "/",
    component: () => import("@/layouts/AppLayout.vue"),
    meta: { requiresAuth: true },
    children: [
      {
        path: "",
        redirect: "/workspace",
      },
      {
        path: "workspace",
        name: "workspace",
        component: () => import("@/features/workspace/WorkspaceView.vue"),
      },
      {
        path: "inbox",
        name: "inbox",
        component: () => import("@/features/workspace/InboxView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_META_READ] },
      },
      {
        path: "assistant",
        name: "assistant",
        component: () => import("@/features/agent/BusinessAssistant.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "qa",
        name: "qa",
        component: () => import("@/features/qa/QaView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "reports",
        name: "reports",
        component: () => import("@/features/analytics/ReportsView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "insights",
        name: "insights",
        component: () => import("@/features/analytics/InsightsView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "dashboard",
        name: "dashboard",
        component: () => import("@/features/analytics/DashboardView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY, PERM_TENANT_AUDIT_READ] },
      },
      {
        path: "analytics",
        name: "analytics",
        component: () => import("@/features/analytics/AnalyticsView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "auction-weekly",
        name: "auction-weekly",
        component: () => import("@/features/analytics/AuctionWeeklyView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "after-sales",
        name: "after-sales",
        component: () => import("@/features/agent/AfterSalesView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE] },
      },
      {
        path: "claims",
        name: "claims",
        component: () => import("@/features/agent/ClaimsView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_AGENT_WORK_ORDER_CREATE] },
      },
      {
        path: "delivery",
        name: "delivery",
        component: () => import("@/features/delivery/DeliveryView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_DELIVERY] },
      },
      {
        path: "vehicle-disposition",
        name: "vehicle-disposition",
        component: () => import("@/features/disposition/DispositionView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_DISPOSITION_READ] },
      },
      {
        path: "agent",
        name: "agent",
        component: () => import("@/features/agent/AgentView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_QA_QUERY] },
      },
      {
        path: "knowledge",
        name: "knowledge",
        component: () => import("@/features/knowledge/KnowledgeView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_KB_READ] },
      },
      {
        path: "policies",
        name: "policies",
        component: () => import("@/features/knowledge/PoliciesView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_DOC_UPLOAD] },
      },
      {
        path: "members",
        name: "members",
        component: () => import("@/features/governance/MembersView.vue"),
        meta: { anyPermissions: [PERM_TENANT_MEMBER_READ, PERM_PROJECT_MEMBER_READ] },
      },
      {
        path: "enterprise",
        name: "enterprise",
        component: () => import("@/features/governance/EnterpriseView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_META_READ] },
      },
      {
        path: "ai-settings",
        name: "ai-settings",
        component: () => import("@/features/governance/AiSettingsView.vue"),
        meta: { anyPermissions: [PERM_PROJECT_KB_MANAGE, PERM_TENANT_AUDIT_READ] },
      },
      {
        path: "audit",
        name: "audit",
        component: () => import("@/features/audit/AuditView.vue"),
        meta: { anyPermissions: [PERM_TENANT_AUDIT_READ, PERM_PROJECT_AUDIT_READ] },
      },
      {
        path: "system",
        name: "system",
        component: () => import("@/features/workspace/SystemStatusView.vue"),
        meta: { anyPermissions: [PERM_TENANT_AUDIT_READ] },
      },
    ],
  },
  {
    path: "/:pathMatch(.*)*",
    redirect: "/workspace",
  },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

let hooksRegistered = false;

router.beforeEach(async (to) => {
  const scopeStore = useScopeStore();
  if (!hooksRegistered) {
    hooksRegistered = true;
    setupScopeSecurityHooks(
      () => {
        if (router.currentRoute.value.path !== "/login") {
          void router.replace("/login");
        }
      },
      () => {
        if (!scopeStore.isAuthenticated) {
          void router.replace("/login");
        } else if (router.currentRoute.value.path !== "/workspace") {
          void router.replace("/workspace");
        }
      },
    );
  }

  await initializeSessionOnce();

  const requiresAuth = to.meta.requiresAuth !== false;
  if (requiresAuth && !scopeStore.isAuthenticated) {
    return {
      path: "/login",
      replace: true,
      query: to.fullPath !== "/workspace" ? { redirect: to.fullPath } : undefined,
    };
  }

  if (to.path === "/login" && scopeStore.isAuthenticated) {
    return { path: "/workspace", replace: true };
  }

  const allowPlatformSystem = to.name === "system" && scopeStore.isPlatformAdmin;
  if (to.meta.anyPermissions && !allowPlatformSystem && !scopeStore.canAny(to.meta.anyPermissions)) {
    ElMessage.warning({
      message: "您暂无该功能的使用权限，如需开通请联系管理员",
      offset: 72,
    });
    return { path: "/workspace", replace: true };
  }

  return true;
});

export default router;
