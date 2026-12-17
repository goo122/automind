import axios from "axios";
import { apiClient, refreshAccessTokenSingleFlight } from "@/api/client";
import type {
  ApiResult,
  AuthTokenData,
  ChangePasswordRequest,
  LoginRequest,
  MeData,
  MetaProbeResponse,
  OidcAuthorizeData,
  OidcCallbackRequest,
  OidcConfigData,
  ReadyStatus,
} from "@/api/types";

export async function login(payload: LoginRequest): Promise<AuthTokenData> {
  const response = await apiClient.post<ApiResult<AuthTokenData>>("/auth/login", payload, {
    meta: { skipAuthRefresh: true, requireScopeMatch: false },
  });
  return response.data.data;
}

export async function refreshSession(): Promise<AuthTokenData> {
  return refreshAccessTokenSingleFlight();
}

export async function logout(csrfToken: string | null): Promise<void> {
  const headers: Record<string, string> = {};
  if (csrfToken) {
    headers["X-CSRF-Token"] = csrfToken;
  }
  await apiClient.post("/auth/logout", undefined, {
    headers,
    meta: { skipAuthRefresh: true, requireScopeMatch: false },
  });
}

export async function fetchMe(): Promise<MeData> {
  const response = await apiClient.get<ApiResult<MeData>>("/auth/me", {
    meta: { requireScopeMatch: false },
  });
  return response.data.data;
}

export async function changePassword(payload: ChangePasswordRequest): Promise<void> {
  await apiClient.post("/auth/password", payload, {
    meta: { requireScopeMatch: false },
  });
}

export async function fetchMetaProbe(): Promise<MetaProbeResponse> {
  const response = await apiClient.get<MetaProbeResponse>("/meta/probe", {
    meta: { skipAuthRefresh: true, requireScopeMatch: false },
  });
  return response.data;
}

export async function fetchHealthReady(): Promise<ReadyStatus> {
  const response = await axios.get<ReadyStatus>("/health/ready", {
    timeout: 5000,
    validateStatus: (status) => status === 200 || status === 503,
  });
  return response.data;
}

export async function fetchOidcConfig(): Promise<OidcConfigData> {
  const response = await apiClient.get<ApiResult<OidcConfigData>>("/auth/oidc/config", {
    meta: { skipAuthRefresh: true, requireScopeMatch: false },
  });
  return response.data.data;
}

export async function startOidcAuthorize(): Promise<OidcAuthorizeData> {
  const response = await apiClient.get<ApiResult<OidcAuthorizeData>>("/auth/oidc/authorize", {
    meta: { skipAuthRefresh: true, requireScopeMatch: false },
  });
  return response.data.data;
}

export async function submitOidcCallback(payload: OidcCallbackRequest): Promise<AuthTokenData> {
  const response = await apiClient.post<ApiResult<AuthTokenData>>("/auth/oidc/callback", payload, {
    meta: { skipAuthRefresh: true, requireScopeMatch: false },
  });
  return response.data.data;
}
