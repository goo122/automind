import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";

type Schema = components["schemas"];
export type Board = Schema["Board"];
export type Edition = Schema["Edition"];
export type Preview = Schema["Preview"];
export type Draft = Schema["Draft"];

export function policyApi(tenant: string, project: string) {
  const path = `/tenants/${tenant}/projects/${project}/policies`;
  return {
    async board() {
      return (await apiClient.get<ApiResult<Board>>(path)).data.data;
    },
    async version(id: string) {
      return (await apiClient.get<ApiResult<string>>(`${path}/versions/${id}`)).data.data;
    },
    async compare(body: Schema["PreviewRequest"]) {
      return (await apiClient.post<ApiResult<Preview>>(path + "/preview", body)).data.data;
    },
    async resolve({ kb_id, topic, hits }: Schema["Gap"]) {
      await apiClient.post(`${path}/gaps/${kb_id}/resolve`, null, { params: { topic, hits } });
    },
  };
}
