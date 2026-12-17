import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";

type Schema = components["schemas"];
export type IntakeHistory = Schema["IntakeHistory"];
export type ClaimCase = Schema["ClaimCase-Output"];
export type Assessment = Schema["Assessment"];
export type Advice = Schema["Advice"];
export type Decision = Schema["Decision-Input"];
export type Citation = Schema["Citation"];

function claimUrl(tenant: string, project: string, number: string) {
  return `/tenants/${tenant}/projects/${project}/after-sales/claims/${encodeURIComponent(number)}`;
}

export async function assessClaim(tenant: string, project: string, number: string) {
  const response = await apiClient.get<ApiResult<Assessment>>(claimUrl(tenant, project, number) + "/assessment");
  return response.data.data;
}

export async function adviseClaim(tenant: string, project: string, number: string) {
  const response = await apiClient.post<ApiResult<Advice>>(claimUrl(tenant, project, number) + "/advice");
  return response.data.data;
}

export async function reviewClaim(tenant: string, project: string, body: Decision, key: string) {
  const response = await apiClient.post<ApiResult<Schema["Review"]>>(
    claimUrl(tenant, project, body.claim.claim_no) + "/reviews", body, { headers: { "Idempotency-Key": key } },
  );
  return response.data.data;
}
export type ClaimPage = Schema["ClaimPage"];
export type PolicyResult = Schema["PolicyResult"];

export async function getClaimPolicies(tenant: string, project: string, claim: string, region: string, date: string) {
  const response = await apiClient.get<ApiResult<PolicyResult>>(
    `/tenants/${tenant}/projects/${project}/after-sales/claims/${encodeURIComponent(claim)}/policies`,
    { params: { region, business_date: date } },
  );
  return response.data.data;
}

export async function getClaims(tenant: string, project: string, params: Record<string, string | number | undefined>) {
  const response = await apiClient.get<ApiResult<ClaimPage>>(
    `/tenants/${tenant}/projects/${project}/after-sales/claims`, { params },
  );
  return response.data.data;
}
export type WorkOrderRequest = Schema["WorkOrderRequest-Input"];
export type ApprovalSubmission = Schema["ApprovalSubmission"];

export type IntakeReference = { type: "vin" | "order" | "deal"; number: string };

export async function getIntakeHistory(tenant: string, project: string, ref: IntakeReference) {
  const response = await apiClient.get<ApiResult<IntakeHistory>>(
    `/tenants/${tenant}/projects/${project}/after-sales/vehicles/${encodeURIComponent(ref.number)}`,
    { params: { reference_type: ref.type } },
  );
  return response.data.data;
}

export async function submitWorkOrder(tenant: string, project: string, payload: WorkOrderRequest, key: string) {
  const response = await apiClient.post<ApiResult<ApprovalSubmission>>(
    `/tenants/${tenant}/projects/${project}/after-sales/work-orders`, payload,
    { headers: { "Idempotency-Key": key } },
  );
  return response.data.data;
}
