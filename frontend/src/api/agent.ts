import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type {
  AgentRunRequest,
  AgentRunResponse,
  ApiResult,
  ApprovalDecisionRequest,
  ApprovalItem,
  Page,
  ToolSpec,
  WorkOrderItem,
} from "@/api/types";

export async function listAgentTools(tenantId: string, projectId: string): Promise<ToolSpec[]> {
  const response = await apiClient.get<ApiResult<ToolSpec[]>>(
    `/tenants/${tenantId}/projects/${projectId}/agent/tools`,
  );
  return response.data.data;
}

export type VehiclePlan = components["schemas"]["VehiclePlan"];
export type BusinessPlan = components["schemas"]["BusinessPlan"];

export async function coordinateBusiness(tenant: string, project: string, instruction: string) {
  const result = await apiClient.post<ApiResult<BusinessPlan>>(
    `/tenants/${tenant}/projects/${project}/agent/coordinate`, { instruction },
  );
  return result.data.data;
}

export async function planVehicle(tenant: string, project: string, instruction: string) {
  const result = await apiClient.post<ApiResult<VehiclePlan>>(
    `/tenants/${tenant}/projects/${project}/agent/plan`, { instruction },
  );
  return result.data.data;
}

export async function runAgent(
  tenantId: string,
  projectId: string,
  payload: AgentRunRequest,
): Promise<AgentRunResponse> {
  const response = await apiClient.post<ApiResult<AgentRunResponse>>(
    `/tenants/${tenantId}/projects/${projectId}/agent/run`,
    payload,
  );
  return response.data.data;
}

export async function listAgentApprovals(
  tenantId: string,
  projectId: string,
  status?: string,
): Promise<Page<ApprovalItem>> {
  const response = await apiClient.get<ApiResult<Page<ApprovalItem>>>(
    `/tenants/${tenantId}/projects/${projectId}/agent/approvals`,
    { params: status ? { status } : undefined },
  );
  return response.data.data;
}

export async function getAgentApproval(tenantId: string, projectId: string, approvalId: string) {
  const response = await apiClient.get<ApiResult<ApprovalItem>>(
    `/tenants/${tenantId}/projects/${projectId}/agent/approvals/${encodeURIComponent(approvalId)}`,
  );
  return response.data.data;
}

export async function decideAgentApproval(
  tenantId: string,
  projectId: string,
  approvalId: string,
  payload: ApprovalDecisionRequest,
  idempotencyKey?: string,
): Promise<ApprovalItem> {
  const key = idempotencyKey ?? crypto.randomUUID();
  const response = await apiClient.post<ApiResult<ApprovalItem>>(
    `/tenants/${tenantId}/projects/${projectId}/agent/approvals/${approvalId}/decision`,
    payload,
    { headers: { "Idempotency-Key": key } },
  );
  return response.data.data;
}

export async function listWorkOrders(
  tenantId: string,
  projectId: string,
): Promise<Page<WorkOrderItem>> {
  const response = await apiClient.get<ApiResult<Page<WorkOrderItem>>>(
    `/tenants/${tenantId}/projects/${projectId}/agent/work-orders`,
  );
  return response.data.data;
}
