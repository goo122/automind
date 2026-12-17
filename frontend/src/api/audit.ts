import { apiClient } from "@/api/client";
import type { ApiResult, AuditEventItem, Page } from "@/api/types";

export interface AuditQueryParams {
  action?: string;
  since?: string;
  until?: string;
  cursor?: string | null;
  pageSize?: number;
}

export async function listTenantAuditEvents(
  tenantId: string,
  params: AuditQueryParams = {},
): Promise<Page<AuditEventItem>> {
  const response = await apiClient.get<ApiResult<Page<AuditEventItem>>>(
    `/tenants/${tenantId}/audit-events`,
    {
      params: {
        action: params.action || undefined,
        since: params.since || undefined,
        until: params.until || undefined,
        cursor: params.cursor ?? undefined,
        page_size: params.pageSize ?? 20,
      },
      meta: { tenantId, projectId: undefined, requireScopeMatch: true },
    },
  );
  return response.data.data;
}

export async function listProjectAuditEvents(
  tenantId: string,
  projectId: string,
  params: AuditQueryParams = {},
): Promise<Page<AuditEventItem>> {
  const response = await apiClient.get<ApiResult<Page<AuditEventItem>>>(
    `/tenants/${tenantId}/projects/${projectId}/audit-events`,
    {
      params: {
        action: params.action || undefined,
        since: params.since || undefined,
        until: params.until || undefined,
        cursor: params.cursor ?? undefined,
        page_size: params.pageSize ?? 20,
      },
    },
  );
  return response.data.data;
}
