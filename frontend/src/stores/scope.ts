import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { ProjectDetail, TenantSummary, UserSummary } from "@/api/types";
import {
  computeEffectivePermissions,
  hasAnyPermission,
  PERM_PROJECT_KB_MANAGE,
  PERM_TENANT_AUDIT_READ,
  type Permission,
} from "@/utils/permissions";

const CSRF_SESSION_KEY = "automind_csrf_token";

type ScopeResetHook = () => void;
type UnauthorizedHook = (reason?: string) => void;
type RevocationHook = (message: string) => void;

export const useScopeStore = defineStore("scope", () => {
  const accessToken = ref<string | null>(null);
  const csrfToken = ref<string | null>(
    typeof window !== "undefined" ? window.sessionStorage.getItem(CSRF_SESSION_KEY) : null,
  );
  const user = ref<UserSummary | null>(null);
  const isPlatformAdmin = ref(false);

  const tenants = ref<TenantSummary[]>([]);
  const projects = ref<ProjectDetail[]>([]);
  const tenantId = ref<string | null>(null);
  const projectId = ref<string | null>(null);
  const activeKnowledgeBaseId = ref<string | null>(null);

  const authInitialized = ref(false);
  const scopeEpoch = ref(0);
  const revocationBanner = ref<string | null>(null);
  const pendingApprovalsCount = ref(0);

  let activeController = new AbortController();
  const resetHooks = new Set<ScopeResetHook>();
  let unauthorizedHook: UnauthorizedHook | null = null;
  let revocationHook: RevocationHook | null = null;

  const isAuthenticated = computed(() => Boolean(accessToken.value && user.value));

  const currentTenant = computed(
    () => tenants.value.find((t) => t.id === tenantId.value) ?? null,
  );

  const currentProject = computed(
    () => projects.value.find((p) => p.id === projectId.value) ?? null,
  );

  const effectivePermissions = computed<ReadonlySet<Permission>>(() =>
    computeEffectivePermissions(
      currentTenant.value?.role ?? null,
      currentProject.value?.project_role ?? null,
    ),
  );

  const isAdmin = computed(
    () =>
      isPlatformAdmin.value ||
      effectivePermissions.value.has(PERM_PROJECT_KB_MANAGE) ||
      effectivePermissions.value.has(PERM_TENANT_AUDIT_READ),
  );

  const canViewTechDetails = computed(() => isAdmin.value);

  function can(permission: Permission): boolean {
    return effectivePermissions.value.has(permission);
  }

  function canAny(required?: readonly Permission[]): boolean {
    return hasAnyPermission(effectivePermissions.value, required);
  }

  function registerScopeResetHook(fn: ScopeResetHook): () => void {
    resetHooks.add(fn);
    return () => {
      resetHooks.delete(fn);
    };
  }

  function setUnauthorizedHook(fn: UnauthorizedHook): void {
    unauthorizedHook = fn;
  }

  function setRevocationHook(fn: RevocationHook): void {
    revocationHook = fn;
  }

  function runResetHooks(): void {
    for (const fn of resetHooks) {
      fn();
    }
  }

  function getAbortSignal(): AbortSignal {
    return activeController.signal;
  }

  function abortInFlight(): void {
    activeController.abort();
    activeController = new AbortController();
  }

  function setAuthTokens(nextAccessToken: string, nextCsrfToken: string, nextUser: UserSummary): void {
    accessToken.value = nextAccessToken;
    csrfToken.value = nextCsrfToken;
    user.value = nextUser;
    if (typeof window !== "undefined") {
      window.sessionStorage.setItem(CSRF_SESSION_KEY, nextCsrfToken);
    }
  }

  function setIdentityProfile(nextUser: UserSummary, nextIsPlatformAdmin: boolean, nextTenants: TenantSummary[]): void {
    user.value = nextUser;
    isPlatformAdmin.value = nextIsPlatformAdmin;
    tenants.value = nextTenants;
    if (!nextTenants.some((t) => t.id === tenantId.value)) {
      tenantId.value = nextTenants[0]?.id ?? null;
      projectId.value = null;
      projects.value = [];
      activeKnowledgeBaseId.value = null;
      runResetHooks();
    }
  }

  function setProjects(nextProjects: ProjectDetail[], preferredProjectId?: string | null): void {
    projects.value = nextProjects;
    const candidate = preferredProjectId ?? projectId.value;
    if (candidate && nextProjects.some((p) => p.id === candidate)) {
      projectId.value = candidate;
    } else {
      projectId.value = nextProjects[0]?.id ?? null;
      activeKnowledgeBaseId.value = null;
      runResetHooks();
    }
  }

  function clearBusinessContext(): void {
    if (typeof window === "undefined" || !projectId.value || !user.value) return;
    const suffix = [tenantId.value, projectId.value, user.value.id].join(".");
    window.sessionStorage.removeItem("intake." + suffix);
    window.sessionStorage.removeItem("inventory." + suffix);
    window.sessionStorage.removeItem("assistant." + suffix);
  }

  function switchTenant(nextTenantId: string | null): void {
    if (tenantId.value === nextTenantId) {
      return;
    }
    abortInFlight();
    scopeEpoch.value += 1;
    clearBusinessContext();
    tenantId.value = nextTenantId;
    projectId.value = null;
    projects.value = [];
    activeKnowledgeBaseId.value = null;
    runResetHooks();
  }

  function switchProject(nextProjectId: string | null): void {
    if (projectId.value === nextProjectId) {
      return;
    }
    abortInFlight();
    scopeEpoch.value += 1;
    clearBusinessContext();
    projectId.value = nextProjectId;
    activeKnowledgeBaseId.value = null;
    runResetHooks();
  }

  function setActiveKnowledgeBase(kbId: string | null): void {
    activeKnowledgeBaseId.value = kbId;
  }

  function setRevocationBanner(message: string | null): void {
    revocationBanner.value = message;
  }

  function setPendingApprovalsCount(count: number): void {
    pendingApprovalsCount.value = Math.max(0, count);
  }

  function markAuthInitialized(): void {
    authInitialized.value = true;
  }

  function notifyUnauthorized(reason?: string): void {
    clearSession(reason);
    if (unauthorizedHook) {
      unauthorizedHook(reason);
    }
  }

  function notifyRevocation(message: string): void {
    clearBusinessContext();
    revocationBanner.value = message;
    if (revocationHook) {
      revocationHook(message);
    }
  }

  function clearSession(reason?: string): void {
    clearBusinessContext();
    abortInFlight();
    scopeEpoch.value += 1;
    accessToken.value = null;
    csrfToken.value = null;
    user.value = null;
    isPlatformAdmin.value = false;
    tenants.value = [];
    projects.value = [];
    tenantId.value = null;
    projectId.value = null;
    activeKnowledgeBaseId.value = null;
    pendingApprovalsCount.value = 0;
    if (reason) {
      revocationBanner.value = reason;
    }
    if (typeof window !== "undefined") {
      window.sessionStorage.removeItem(CSRF_SESSION_KEY);
    }
    runResetHooks();
  }

  return {
    accessToken,
    csrfToken,
    user,
    isPlatformAdmin,
    tenants,
    projects,
    tenantId,
    projectId,
    activeKnowledgeBaseId,
    authInitialized,
    scopeEpoch,
    revocationBanner,
    pendingApprovalsCount,
    isAuthenticated,
    currentTenant,
    currentProject,
    effectivePermissions,
    isAdmin,
    canViewTechDetails,
    can,
    canAny,
    registerScopeResetHook,
    setUnauthorizedHook,
    setRevocationHook,
    getAbortSignal,
    abortInFlight,
    setAuthTokens,
    setIdentityProfile,
    setProjects,
    switchTenant,
    switchProject,
    setActiveKnowledgeBase,
    setRevocationBanner,
    setPendingApprovalsCount,
    markAuthInitialized,
    notifyUnauthorized,
    notifyRevocation,
    clearSession,
  };
});
