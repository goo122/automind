import axios, {
  AxiosError,
  type AxiosInstance,
  type AxiosRequestConfig,
  type AxiosResponse,
} from "axios";
import {
  ApiRequestError,
  type ApiErrorPayload,
  type ApiResult,
  type AuthTokenData,
  type RequestMeta,
} from "@/api/types";
import { useScopeStore } from "@/stores/scope";

declare module "axios" {
  export interface AxiosRequestConfig {
    meta?: RequestMeta;
    _retried?: boolean;
  }
}

export const apiClient: AxiosInstance = axios.create({
  baseURL: "/api/v1",
  timeout: 60000,
  withCredentials: true,
});

let refreshInFlight: Promise<AuthTokenData> | null = null;
let revocationVerifier: ((failedTenantId?: string | null, failedProjectId?: string | null) => Promise<void>) | null =
  null;

export function registerRevocationVerifier(
  fn: (failedTenantId?: string | null, failedProjectId?: string | null) => Promise<void>,
): void {
  revocationVerifier = fn;
}

export function triggerRevocationCheckIfNeeded(
  status: number,
  message: string,
  failedTenantId?: string | null,
  failedProjectId?: string | null,
): void {
  const scopeStore = useScopeStore();
  if (
    revocationVerifier &&
    scopeStore.isAuthenticated &&
    (status === 403 ||
      (status === 404 && (message === "Project not found" || message === "Tenant not found")))
  ) {
    void revocationVerifier(failedTenantId, failedProjectId);
  }
}

export function isTransientReadError(error: unknown): boolean {
  return error instanceof ApiRequestError && !error.isAborted && !error.isStaleScope &&
    (error.code === "NETWORK_ERROR" || [502, 503, 504].includes(error.status));
}

export function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`;
}

export function etagForRevision(revision: number): string {
  return `"${revision}"`;
}

async function performSingleFlightRefresh(): Promise<AuthTokenData> {
  if (refreshInFlight) {
    return refreshInFlight;
  }
  const scopeStore = useScopeStore();
  refreshInFlight = (async () => {
    const headers: Record<string, string> = {};
    if (scopeStore.csrfToken) {
      headers["X-CSRF-Token"] = scopeStore.csrfToken;
    }
    const resp = await apiClient.post<ApiResult<AuthTokenData>>("/auth/refresh", undefined, {
      headers,
      meta: {
        skipAuthRefresh: true,
        requireScopeMatch: false,
      },
    });
    const tokenData = resp.data.data;
    scopeStore.setAuthTokens(tokenData.access_token, tokenData.csrf_token, tokenData.user);
    return tokenData;
  })();

  try {
    return await refreshInFlight;
  } finally {
    refreshInFlight = null;
  }
}

export async function refreshAccessTokenSingleFlight(): Promise<AuthTokenData> {
  return performSingleFlightRefresh();
}

function normalizeAxiosError(err: AxiosError<ApiErrorPayload>): ApiRequestError {
  if (err.code === "ERR_CANCELED" || axios.isCancel(err)) {
    return new ApiRequestError({
      status: 0,
      code: "REQUEST_ABORTED",
      message: "请求已取消",
      isAborted: true,
    });
  }
  const status = err.response?.status ?? 0;
  const payload = err.response?.data;
  if (payload && typeof payload === "object" && "error" in payload && payload.error) {
    return new ApiRequestError({
      status,
      code: payload.error.code,
      message: payload.error.message,
      requestId: payload.request_id,
      details: payload.error.details ?? null,
    });
  }
  return new ApiRequestError({
    status,
    code: status ? `HTTP_${status}` : "NETWORK_ERROR",
    message: err.message || "网络请求失败",
  });
}

apiClient.interceptors.request.use((config) => {
  const scopeStore = useScopeStore();
  if (scopeStore.accessToken) {
    config.headers.Authorization = `Bearer ${scopeStore.accessToken}`;
  }
  const method = (config.method ?? "get").toLowerCase();
  if (scopeStore.csrfToken && ["post", "put", "patch", "delete"].includes(method)) {
    if (!config.headers["X-CSRF-Token"]) {
      config.headers["X-CSRF-Token"] = scopeStore.csrfToken;
    }
  }
  if (!config.signal && !config.meta?.skipAuthRefresh) {
    config.signal = scopeStore.getAbortSignal();
  }
  if (!config.meta) {
    config.meta = {};
  }
  if (config.meta.scopeEpoch === undefined) {
    config.meta.scopeEpoch = scopeStore.scopeEpoch;
  }
  if (config.meta.tenantId === undefined) {
    config.meta.tenantId = scopeStore.tenantId;
  }
  if (config.meta.projectId === undefined) {
    config.meta.projectId = scopeStore.projectId;
  }
  if (config.meta.requireScopeMatch === undefined) {
    config.meta.requireScopeMatch = Boolean(config.url?.startsWith("/tenants/"));
  }
  return config;
});

apiClient.interceptors.response.use(
  (response: AxiosResponse) => {
    const scopeStore = useScopeStore();
    const meta = response.config.meta;
    if (meta?.requireScopeMatch) {
      if (
        meta.scopeEpoch !== scopeStore.scopeEpoch ||
        meta.tenantId !== scopeStore.tenantId ||
        meta.projectId !== scopeStore.projectId
      ) {
        return Promise.reject(
          new ApiRequestError({
            status: response.status,
            code: "STALE_SCOPE_RESPONSE",
            message: "上下文已切换，已丢弃过期响应",
            isStaleScope: true,
          }),
        );
      }
    }
    return response;
  },
  async (error: unknown) => {
    if (error instanceof ApiRequestError) {
      return Promise.reject(error);
    }
    if (!axios.isAxiosError<ApiErrorPayload>(error)) {
      return Promise.reject(
        new ApiRequestError({
          status: 0,
          code: "UNKNOWN_ERROR",
          message: error instanceof Error ? error.message : "未知请求错误",
        }),
      );
    }

    const originalConfig: AxiosRequestConfig | undefined = error.config;
    const scopeStore = useScopeStore();

    if (axios.isCancel(error) || error.code === "ERR_CANCELED") {
      return Promise.reject(normalizeAxiosError(error));
    }

    const status = error.response?.status ?? 0;
    const errCode = error.response?.data?.error?.code;

    // Single-flight refresh on 401 when allowed
    if (
      status === 401 &&
      originalConfig &&
      !originalConfig._retried &&
      !originalConfig.meta?.skipAuthRefresh &&
      scopeStore.csrfToken
    ) {
      try {
        originalConfig._retried = true;
        const refreshed = await performSingleFlightRefresh();
        originalConfig.headers = originalConfig.headers ?? {};
        originalConfig.headers.Authorization = `Bearer ${refreshed.access_token}`;
        originalConfig.signal = scopeStore.getAbortSignal();
        return await apiClient.request(originalConfig);
      } catch {
        scopeStore.notifyUnauthorized("登录状态已过期或会话已被注销，请重新登录。");
        return Promise.reject(normalizeAxiosError(error));
      }
    }

    if (status === 401 && !originalConfig?.meta?.skipAuthRefresh) {
      scopeStore.notifyUnauthorized("登录凭证已失效，请重新登录。");
    }

    const normalized = normalizeAxiosError(error);

    // Trigger real-time revocation check when scoped access is denied/not found at tenant/project boundary
    if (originalConfig?.meta?.requireScopeMatch) {
      triggerRevocationCheckIfNeeded(
        status,
        normalized.message,
        originalConfig.meta.tenantId,
        originalConfig.meta.projectId,
      );
    }

    if (errCode === "SESSION_EXPIRED" && !originalConfig?.meta?.skipAuthRefresh) {
      scopeStore.notifyUnauthorized("登录会话已过期，请重新登录。");
    }

    return Promise.reject(normalized);
  },
);
