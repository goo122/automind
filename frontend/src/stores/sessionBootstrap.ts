import { fetchMe, refreshSession } from "@/api/auth";
import { registerRevocationVerifier } from "@/api/client";
import { listProjects } from "@/api/org";
import { ApiRequestError } from "@/api/types";
import { useScopeStore } from "@/stores/scope";

let initPromise: Promise<void> | null = null;
let revocationCheckInFlight: Promise<void> | null = null;

export async function hydrateWorkspaceContext(preferredTenantId?: string | null): Promise<void> {
  const scopeStore = useScopeStore();
  if (!scopeStore.isAuthenticated) {
    return;
  }
  const me = await fetchMe();
  scopeStore.setIdentityProfile(me.user, me.is_platform_admin, me.tenants);

  if (preferredTenantId && me.tenants.some((t) => t.id === preferredTenantId)) {
    scopeStore.switchTenant(preferredTenantId);
  } else if (!scopeStore.tenantId && me.tenants.length > 0) {
    scopeStore.switchTenant(me.tenants[0].id);
  }

  if (scopeStore.tenantId) {
    const projectPage = await listProjects(scopeStore.tenantId);
    scopeStore.setProjects(projectPage.items);
  } else {
    scopeStore.setProjects([]);
  }
}

export async function reloadProjectsForTenant(tenantId: string): Promise<void> {
  const scopeStore = useScopeStore();
  scopeStore.switchTenant(tenantId);
  const projectPage = await listProjects(tenantId);
  if (scopeStore.tenantId !== tenantId) {
    return;
  }
  scopeStore.setProjects(projectPage.items);
}

export async function initializeSessionOnce(): Promise<void> {
  const scopeStore = useScopeStore();
  if (scopeStore.authInitialized) {
    return;
  }
  if (initPromise) {
    return initPromise;
  }

  initPromise = (async () => {
    try {
      if (!scopeStore.accessToken && scopeStore.csrfToken) {
        await refreshSession();
        await hydrateWorkspaceContext();
      }
    } catch {
      scopeStore.clearSession();
    } finally {
      scopeStore.markAuthInitialized();
      initPromise = null;
    }
  })();

  return initPromise;
}

export function setupScopeSecurityHooks(
  onUnauthorizedRedirect: () => void,
  onRevocationRedirect: () => void,
): void {
  const scopeStore = useScopeStore();

  scopeStore.setUnauthorizedHook(() => {
    onUnauthorizedRedirect();
  });

  scopeStore.setRevocationHook(() => {
    onRevocationRedirect();
  });

  registerRevocationVerifier(async (failedTenantId?: string | null, failedProjectId?: string | null) => {
    if (revocationCheckInFlight || !scopeStore.isAuthenticated) {
      return revocationCheckInFlight ?? Promise.resolve();
    }
    revocationCheckInFlight = (async () => {
      try {
        const me = await fetchMe();
        const stillInFailedTenant =
          !failedTenantId || me.tenants.some((t) => t.id === failedTenantId);

        scopeStore.setIdentityProfile(me.user, me.is_platform_admin, me.tenants);

        if (!stillInFailedTenant) {
          scopeStore.notifyRevocation(
            "您在当前租户的访问权限已被移除，系统已立即退出并清理该租户视图。",
          );
          if (scopeStore.tenantId) {
            const nextProjects = await listProjects(scopeStore.tenantId);
            scopeStore.setProjects(nextProjects.items);
          }
          return;
        }

        if (failedTenantId && failedProjectId) {
          const projectPage = await listProjects(failedTenantId);
          const stillInFailedProject = projectPage.items.some((p) => p.id === failedProjectId);
          if (!stillInFailedProject) {
            scopeStore.abortInFlight();
            scopeStore.setProjects(projectPage.items, projectPage.items[0]?.id ?? null);
            scopeStore.notifyRevocation(
              "您在该项目空间的权限已被管理员移除，已立即退出受保护工作区。",
            );
          }
        }
      } catch (err) {
        if (err instanceof ApiRequestError && err.status === 401) {
          scopeStore.notifyUnauthorized("登录凭证已失效，请重新登录。");
        }
      } finally {
        revocationCheckInFlight = null;
      }
    })();

    return revocationCheckInFlight;
  });
}
