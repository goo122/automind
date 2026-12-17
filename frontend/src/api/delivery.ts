import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";

export type DeliveryItem = components["schemas"]["DeliveryItem"];
export type DeliveryList = components["schemas"]["DeliveryList"];
export type DeliveryUpdate = components["schemas"]["DeliveryUpdate"];

export async function listDeliveries(tenant: string, project: string, params: {
  search: string; view: string; offset: number;
}) {
  const response = await apiClient.get<ApiResult<DeliveryList>>(
    `/tenants/${tenant}/projects/${project}/delivery`, { params },
  );
  return response.data.data;
}

export async function updateDelivery(tenant: string, project: string, id: string, body: DeliveryUpdate) {
  await apiClient.put<ApiResult<number>>(`/tenants/${tenant}/projects/${project}/delivery/${id}`, body);
}
