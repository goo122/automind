import { apiClient, createIdempotencyKey, etagForRevision } from "@/api/client";
import type {
  ApiResult,
  CreateProjectRequest,
  Page,
  ProjectDetail,
  ProjectMemberItem,
  TenantMemberItem,
  TenantSummary,
  UpsertProjectMemberRequest,
  UpsertTenantMemberRequest,
} from "@/api/types";

export async function listTenants(): Promise<Page<TenantSummary>> {
  const response = await apiClient.get<ApiResult<Page<TenantSummary>>>("/tenants", {
    meta: { requireScopeMatch: false },
  });
  return response.data.data;
}

export async function listProjects(tenantId: string): Promise<Page<ProjectDetail>> {
  const response = await apiClient.get<ApiResult<Page<ProjectDetail>>>(
    `/tenants/${tenantId}/projects`,
    {
      meta: { tenantId, projectId: null, requireScopeMatch: false },
    },
  );
  return response.data.data;
}

export async function getProject(tenantId: string, projectId: string): Promise<ProjectDetail> {
  const response = await apiClient.get<ApiResult<ProjectDetail>>(
    `/tenants/${tenantId}/projects/${projectId}`,
  );
  return response.data.data;
}

export async function createProject(
  tenantId: string,
  payload: CreateProjectRequest,
): Promise<ProjectDetail> {
  const response = await apiClient.post<ApiResult<ProjectDetail>>(
    `/tenants/${tenantId}/projects`,
    payload,
    {
      headers: {
        "Idempotency-Key": createIdempotencyKey(),
      },
      meta: { tenantId, projectId: null, requireScopeMatch: false },
    },
  );
  return response.data.data;
}

export async function listTenantMembers(
  tenantId: string,
  cursor?: string | null,
  pageSize = 50,
): Promise<Page<TenantMemberItem>> {
  const response = await apiClient.get<ApiResult<Page<TenantMemberItem>>>(
    `/tenants/${tenantId}/members`,
    {
      params: {
        cursor: cursor ?? undefined,
        page_size: pageSize,
      },
    },
  );
  return response.data.data;
}

export async function upsertTenantMember(
  tenantId: string,
  userId: string,
  payload: UpsertTenantMemberRequest,
  options: { revision?: number; isCreate?: boolean },
): Promise<TenantMemberItem> {
  const headers: Record<string, string> = {};
  if (options.isCreate) {
    headers["If-None-Match"] = "*";
  } else if (options.revision !== undefined) {
    headers["If-Match"] = etagForRevision(options.revision);
  }
  const response = await apiClient.put<ApiResult<TenantMemberItem>>(
    `/tenants/${tenantId}/members/${userId}`,
    payload,
    { headers },
  );
  return response.data.data;
}

export async function deleteTenantMember(
  tenantId: string,
  userId: string,
  revision: number,
): Promise<void> {
  await apiClient.delete(`/tenants/${tenantId}/members/${userId}`, {
    headers: {
      "If-Match": etagForRevision(revision),
    },
  });
}

export async function listProjectMembers(
  tenantId: string,
  projectId: string,
  cursor?: string | null,
  pageSize = 50,
): Promise<Page<ProjectMemberItem>> {
  const response = await apiClient.get<ApiResult<Page<ProjectMemberItem>>>(
    `/tenants/${tenantId}/projects/${projectId}/members`,
    {
      params: {
        cursor: cursor ?? undefined,
        page_size: pageSize,
      },
    },
  );
  return response.data.data;
}

export async function upsertProjectMember(
  tenantId: string,
  projectId: string,
  userId: string,
  payload: UpsertProjectMemberRequest,
  options: { revision?: number; isCreate?: boolean },
): Promise<ProjectMemberItem> {
  const headers: Record<string, string> = {};
  if (options.isCreate) {
    headers["If-None-Match"] = "*";
  } else if (options.revision !== undefined) {
    headers["If-Match"] = etagForRevision(options.revision);
  }
  const response = await apiClient.put<ApiResult<ProjectMemberItem>>(
    `/tenants/${tenantId}/projects/${projectId}/members/${userId}`,
    payload,
    { headers },
  );
  return response.data.data;
}

export async function deleteProjectMember(
  tenantId: string,
  projectId: string,
  userId: string,
  revision: number,
): Promise<void> {
  await apiClient.delete(`/tenants/${tenantId}/projects/${projectId}/members/${userId}`, {
    headers: {
      "If-Match": etagForRevision(revision),
    },
  });
}
