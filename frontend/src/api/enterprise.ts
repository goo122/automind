import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";

export type EnterpriseSchemas = components["schemas"];
export type EnterpriseOverview = EnterpriseSchemas["Overview"];
export type EnterpriseBalance = EnterpriseSchemas["Balance"];
export type EnterpriseDispatch = EnterpriseSchemas["Dispatch"];
export type EnterpriseRecord = EnterpriseSchemas["Record"];
export type EnterpriseWriteState = EnterpriseSchemas["WriteState"];
export type EnterpriseSyncResult = EnterpriseSchemas["SyncResult"];

function baseUrl(tenantId: string, projectId: string): string {
  return `/tenants/${tenantId}/projects/${projectId}/enterprise`;
}

export async function getEnterpriseOverview(
  tenantId: string,
  projectId: string,
  params: { stream?: string; offset?: number },
): Promise<EnterpriseOverview> {
  const res = await apiClient.get<ApiResult<EnterpriseOverview>>(baseUrl(tenantId, projectId), {
    params,
  });
  return res.data.data;
}

export async function getEnterpriseBalance(
  tenantId: string,
  projectId: string,
  stream: string,
): Promise<EnterpriseBalance> {
  const res = await apiClient.get<ApiResult<EnterpriseBalance>>(
    `${baseUrl(tenantId, projectId)}/balance/${stream}`,
  );
  return res.data.data;
}

export async function getEnterpriseMessages(
  tenantId: string,
  projectId: string,
): Promise<EnterpriseDispatch> {
  const res = await apiClient.get<ApiResult<EnterpriseDispatch>>(
    `${baseUrl(tenantId, projectId)}/messages`,
  );
  return res.data.data;
}

export async function syncEnterpriseBatch(
  tenantId: string,
  projectId: string,
  batch: unknown,
): Promise<EnterpriseSyncResult> {
  const res = await apiClient.post<ApiResult<EnterpriseSyncResult>>(
    `${baseUrl(tenantId, projectId)}/sync`,
    batch,
  );
  return res.data.data;
}

export async function createEnterpriseWriteback(
  tenantId: string,
  projectId: string,
  body: { id: string; external_id: string; expected: number; target: string },
): Promise<void> {
  await apiClient.post(`${baseUrl(tenantId, projectId)}/writes`, body);
}

export async function retryEnterpriseWriteback(
  tenantId: string,
  projectId: string,
  writeId: string,
  attempt: number,
): Promise<void> {
  await apiClient.post(`${baseUrl(tenantId, projectId)}/writes/${writeId}/retry`, null, {
    params: { attempt },
  });
}
