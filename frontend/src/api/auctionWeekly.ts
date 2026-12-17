import { apiClient } from "@/api/client";
import type { components, paths } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";

type Schema = components["schemas"];
export type AuctionWeeklyComparison = Schema["AuctionWeeklyComparison"];
export type AuctionWeeklyDeals = Schema["AuctionWeeklyDeals"];
export type AuctionWeeklyGroup = Schema["AuctionWeeklyGroup"];
type WeeklyQuery = NonNullable<paths["/api/v1/tenants/{tenant_id}/projects/{project_id}/analytics/auction-weekly"]["get"]["parameters"]["query"]>;
type DealsQuery = NonNullable<paths["/api/v1/tenants/{tenant_id}/projects/{project_id}/analytics/auction-weekly/deals"]["get"]["parameters"]["query"]>;

export async function getAuctionWeekly(tenant: string, project: string, params: WeeklyQuery) {
  const response = await apiClient.get<ApiResult<AuctionWeeklyComparison>>(
    `/tenants/${tenant}/projects/${project}/analytics/auction-weekly`, { params },
  );
  return response.data.data;
}

export async function getAuctionWeeklyDeals(tenant: string, project: string, params: DealsQuery) {
  const response = await apiClient.get<ApiResult<AuctionWeeklyDeals>>(
    `/tenants/${tenant}/projects/${project}/analytics/auction-weekly/deals`, { params },
  );
  return response.data.data;
}
