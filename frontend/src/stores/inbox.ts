import { defineStore } from "pinia";
import { ref } from "vue";
import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type { ApiResult } from "@/api/types";
import { formatApiErrorMessage } from "@/utils/errors";
import { useScopeStore } from "./scope";

type Inbox = components["schemas"]["Inbox"];
export type Task = components["schemas"]["InboxItem"];

export const useInboxStore = defineStore("inbox", () => {
  const scope = useScopeStore();
  const data = ref<Inbox>();
  const loading = ref(false);
  const error = ref("");
  let request = 0;
  let inFlight: Promise<void> | null = null;
  scope.registerScopeResetHook(() => {
    ++request;
    data.value = undefined;
    loading.value = false;
    error.value = "";
    inFlight = null;
  });

  async function refresh(item?: Task | components["schemas"]["ReviewItem"], action?: "accept" | "review" | "rate", rating?: number, method?: string) {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId) return;
    if (!item && loading.value) return;
    if (item && inFlight) {
      await inFlight;
      if (scope.tenantId !== tenantId || scope.projectId !== projectId) return;
    }
    const id = ++request;
    loading.value = true;
    error.value = "";
    const task = (async () => {
      try {
        const response = await apiClient.post<ApiResult<Inbox>>(
          `/tenants/${tenantId}/projects/${projectId}/inbox/${action ? "dispatch" : "scan"}`,
          item && "version" in item ? { key: item.key, version: item.version, action, rating, method: method || undefined }
            : item && action ? { key: item.key, version: item.assignment_version, action }
            : item ? { key: item.key, revision: item.revision } : null,
        );
        if (id === request) data.value = response.data.data;
      } catch (err) {
        if (id !== request) return;
        if (!item) data.value = undefined;
        error.value = formatApiErrorMessage(err, "待办加载失败，请刷新后重试。");
      } finally {
        if (id === request) loading.value = false;
      }
    })();
    inFlight = task;
    try {
      await task;
    } finally {
      if (inFlight === task) inFlight = null;
    }
  }

  async function acknowledgeBatch(items: Task[]) {
    const { tenantId, projectId } = scope;
    if (!tenantId || !projectId || items.length === 0) return;
    if (inFlight) {
      await inFlight;
      if (scope.tenantId !== tenantId || scope.projectId !== projectId) return;
    }
    const id = ++request;
    loading.value = true;
    error.value = "";
    const task = (async () => {
      try {
        const response = await apiClient.post<ApiResult<Inbox>>(
          `/tenants/${tenantId}/projects/${projectId}/inbox/acknowledge-batch`,
          { receipts: items.map((i) => ({ key: i.key, revision: i.revision })) },
        );
        if (id === request) data.value = response.data.data;
      } catch (err) {
        if (id !== request) return;
        error.value = formatApiErrorMessage(err, "批量确认失败，请刷新后重试。");
      } finally {
        if (id === request) loading.value = false;
      }
    })();
    inFlight = task;
    try {
      await task;
    } finally {
      if (inFlight === task) inFlight = null;
    }
  }

  return { data, loading, error, refresh, acknowledgeBatch };
});
