import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";

type Schemas = components["schemas"];
export type InventoryRun = Schemas["InventoryRun"];
export type DispositionCandidates = Schemas["DispositionCandidates"];
export type DispositionDeal = Schemas["DispositionDeal"];
export type DispositionEvidence = Schemas["DispositionEvidence"];
export type DispositionBatchInput = Schemas["DispositionBatchInput"];
export type PriceAdjustmentSubmission = Schemas["PriceAdjustmentSubmission"];

const projectPath = (tenantId: string, projectId: string) =>
  `/tenants/${tenantId}/projects/${projectId}`;

export function inventoryTasks(tenant: string, project: string) {
  const path = projectPath(tenant, project) + "/agent/inventory-runs";
  return {
    async start(instruction: string, confirmed_vin?: string) {
      return (await apiClient.post<ApiResult<InventoryRun>>(path, { instruction, confirmed_vin })).data.data;
    },
    async get(id: string) {
      return (await apiClient.get<ApiResult<InventoryRun>>(path + "/" + id)).data.data;
    },
    async advance(run: InventoryRun, vin?: string) {
      return (await apiClient.post<ApiResult<InventoryRun>>(`${path}/${run.id}/advance`, { revision: run.revision, vin })).data.data;
    },
  };
}

export async function listDispositionCandidates(
  tenantId: string,
  projectId: string,
  params: { region?: string; status?: string; search?: string; offset: number; limit: number },
) {
  const response = await apiClient.get<ApiResult<DispositionCandidates>>(
    `${projectPath(tenantId, projectId)}/vehicles/disposition-candidates`, { params },
  );
  return response.data.data;
}

export async function getDispositionEvidence(tenantId: string, projectId: string, vin: string) {
  const response = await apiClient.get<ApiResult<DispositionEvidence>>(
    `${projectPath(tenantId, projectId)}/vehicles/${encodeURIComponent(vin)}/disposition-evidence`,
  );
  return response.data.data;
}

export async function getDispositionDeal(tenantId: string, projectId: string, dealNo: string) {
  const response = await apiClient.get<ApiResult<DispositionDeal>>(
    `${projectPath(tenantId, projectId)}/vehicles/auction-deals/${encodeURIComponent(dealNo)}`,
  );
  return response.data.data;
}

export async function confirmDispositionBatch(
  tenantId: string, projectId: string, data: DispositionBatchInput,
) {
  await apiClient.put<ApiResult<Schemas["DispositionBatch"]>>(
    `${projectPath(tenantId, projectId)}/vehicles/disposition-batch`, data,
  );
}

export async function requestPriceAdjustment(
  tenantId: string, projectId: string, data: Schemas["PriceAdjustmentRequest-Input"], key: string,
) {
  const response = await apiClient.post<ApiResult<PriceAdjustmentSubmission>>(
    `${projectPath(tenantId, projectId)}/agent/price-adjustments`, data,
    { headers: { "Idempotency-Key": key } },
  );
  return response.data.data;
}
