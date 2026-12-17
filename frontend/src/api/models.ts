import { apiClient, etagForRevision } from "@/api/client";
import type {
  ApiResult,
  ModelProfileSummary,
  ProjectAiSettingsDetail,
  TenantUsageSummary,
  UpdateProjectAiSettingsRequest,
} from "@/api/types";

export async function listProjectModelProfiles(
  tenantId: string,
  projectId: string,
): Promise<ModelProfileSummary[]> {
  const response = await apiClient.get<ApiResult<ModelProfileSummary[]>>(
    `/tenants/${tenantId}/projects/${projectId}/model-profiles`,
  );
  return response.data.data;
}

export async function getProjectAiSettings(
  tenantId: string,
  projectId: string,
): Promise<ProjectAiSettingsDetail> {
  const response = await apiClient.get<ApiResult<ProjectAiSettingsDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/ai-settings`,
  );
  return response.data.data;
}

export async function updateProjectAiSettings(
  tenantId: string,
  projectId: string,
  revision: number,
  payload: UpdateProjectAiSettingsRequest,
): Promise<ProjectAiSettingsDetail> {
  const response = await apiClient.put<ApiResult<ProjectAiSettingsDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/ai-settings`,
    payload,
    {
      headers: {
        "If-Match": etagForRevision(revision),
      },
    },
  );
  return response.data.data;
}

export async function getTenantUsageSummary(
  tenantId: string,
  budgetDate?: string,
): Promise<TenantUsageSummary> {
  const response = await apiClient.get<ApiResult<TenantUsageSummary>>(
    `/tenants/${tenantId}/usage-summary`,
    {
      params: budgetDate ? { budget_date: budgetDate } : undefined,
      meta: { tenantId, projectId: undefined, requireScopeMatch: true },
    },
  );
  return response.data.data;
}
