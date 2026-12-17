import {
  apiClient,
  createIdempotencyKey,
  refreshAccessTokenSingleFlight,
  triggerRevocationCheckIfNeeded,
} from "@/api/client";
import {
  ApiRequestError,
  type ApiErrorPayload,
  type ApiResult,
  type ConversationSummary,
  type MessageItem,
  type Page,
  type QueryBody,
  type QueryData,
} from "@/api/types";
import { useScopeStore } from "@/stores/scope";

export interface StreamStageEvent {
  stage: string;
  label?: string;
  lex_hits?: number;
  vec_hits?: number;
  returned_hits?: number;
}

export interface StreamLatencyMetrics {
  delivery_mode: "post_verification_chunked" | string;
  chunk_size_chars: number;
  first_stage_ms: number | null;
  first_content_ms: number | null;
  total_ms: number;
}

export async function queryKnowledgeBase(
  tenantId: string,
  projectId: string,
  kbId: string,
  payload: QueryBody,
  idempotencyKey?: string,
): Promise<QueryData> {
  const response = await apiClient.post<ApiResult<QueryData>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/query`,
    payload,
    {
      headers: {
        "Idempotency-Key": idempotencyKey ?? createIdempotencyKey(),
      },
    },
  );
  return response.data.data;
}

function parseSseBlock(block: string): { event: string; data: string } | null {
  const lines = block.split(/\r?\n/);
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of lines) {
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }
  if (dataLines.length === 0) {
    return null;
  }
  return { event: eventName, data: dataLines.join("\n") };
}

export async function streamQueryKnowledgeBase(
  tenantId: string,
  projectId: string,
  kbId: string,
  payload: QueryBody,
  callbacks: {
    idempotencyKey?: string;
    signal?: AbortSignal;
    onStage?: (event: StreamStageEvent) => void;
    onDelta?: (delta: string) => void;
    onMetrics?: (metrics: StreamLatencyMetrics) => void;
  },
): Promise<QueryData> {
  const scopeStore = useScopeStore();
  const idemKey = callbacks.idempotencyKey ?? createIdempotencyKey();
  const url = `/api/v1/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/query/stream`;
  const reqScopeEpoch = scopeStore.scopeEpoch;

  const doFetch = async (token: string | null): Promise<Response> => {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      "Idempotency-Key": idemKey,
    };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    if (scopeStore.csrfToken) {
      headers["X-CSRF-Token"] = scopeStore.csrfToken;
    }
    return fetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: callbacks.signal,
    });
  };

  let resp = await doFetch(scopeStore.accessToken);
  if (resp.status === 401 && scopeStore.csrfToken) {
    try {
      const refreshed = await refreshAccessTokenSingleFlight();
      resp = await doFetch(refreshed.access_token);
    } catch {
      scopeStore.notifyUnauthorized("登录状态已过期或会话已被注销，请重新登录。");
      throw new ApiRequestError({
        status: 401,
        code: "SESSION_EXPIRED",
        message: "登录状态已过期，请重新登录",
      });
    }
  }

  if (!resp.ok) {
    let errPayload: ApiErrorPayload | null = null;
    try {
      errPayload = (await resp.json()) as ApiErrorPayload;
    } catch {
      errPayload = null;
    }
    const errMessage = errPayload?.error?.message ?? `请求失败 (${resp.status})`;
    if (resp.status === 401) {
      scopeStore.notifyUnauthorized("登录凭证已失效，请重新登录。");
    } else {
      triggerRevocationCheckIfNeeded(resp.status, errMessage, tenantId, projectId);
    }
    throw new ApiRequestError({
      status: resp.status,
      code: errPayload?.error?.code ?? `HTTP_${resp.status}`,
      message: errMessage,
      requestId: errPayload?.request_id ?? "-",
      details: errPayload?.error?.details ?? null,
    });
  }

  if (!resp.body) {
    return queryKnowledgeBase(tenantId, projectId, kbId, payload, idemKey);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let finalResult: QueryData | null = null;

  const processBlock = (rawBlock: string): void => {
    const parsed = parseSseBlock(rawBlock);
    if (!parsed) {
      return;
    }
    const obj = JSON.parse(parsed.data) as Record<string, unknown>;
    if (
      reqScopeEpoch !== scopeStore.scopeEpoch ||
      tenantId !== scopeStore.tenantId ||
      projectId !== scopeStore.projectId
    ) {
      throw new ApiRequestError({
        status: 200,
        code: "STALE_SCOPE_RESPONSE",
        message: "上下文已切换，已丢弃过期响应",
        isStaleScope: true,
      });
    }
    if (parsed.event === "stage") {
      callbacks.onStage?.(obj as unknown as StreamStageEvent);
    } else if (parsed.event === "delta") {
      const deltaText = typeof obj.delta === "string" ? obj.delta : "";
      if (deltaText) {
        callbacks.onDelta?.(deltaText);
      }
    } else if (parsed.event === "error") {
      const status = typeof obj.status_code === "number" ? obj.status_code : 500;
      const errDetail = (obj.error ?? {}) as {
        code?: string;
        message?: string;
        details?: Record<string, unknown> | null;
      };
      const errMessage = errDetail.message ?? "问答流执行失败";
      if (status === 401) {
        scopeStore.notifyUnauthorized("会话权限已失效，请重新登录。");
      } else {
        triggerRevocationCheckIfNeeded(status, errMessage, tenantId, projectId);
      }
      throw new ApiRequestError({
        status,
        code: errDetail.code ?? `HTTP_${status}`,
        message: errMessage,
        requestId: typeof obj.request_id === "string" ? obj.request_id : "-",
        details: errDetail.details ?? null,
      });
    } else if (parsed.event === "final") {
      const envelope = obj as unknown as ApiResult<QueryData> & {
        stream_metrics?: StreamLatencyMetrics;
      };
      if (envelope.stream_metrics) {
        callbacks.onMetrics?.(envelope.stream_metrics);
      }
      finalResult = envelope.data;
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      let sepIdx = buffer.search(/\r?\n\r?\n/);
      while (sepIdx !== -1) {
        const block = buffer.slice(0, sepIdx);
        const matchLen = buffer.slice(sepIdx).match(/^\r?\n\r?\n/)?.[0].length ?? 2;
        buffer = buffer.slice(sepIdx + matchLen);
        processBlock(block);
        sepIdx = buffer.search(/\r?\n\r?\n/);
      }
    }
    if (buffer.trim()) {
      processBlock(buffer.trim());
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiRequestError({
        status: 0,
        code: "REQUEST_ABORTED",
        message: "工作区上下文已切换，已取消当前问答请求",
        isAborted: true,
      });
    }
    throw err;
  } finally {
    reader.releaseLock();
  }

  if (finalResult === null) {
    throw new ApiRequestError({
      status: 500,
      code: "STREAM_INCOMPLETE",
      message: "流式响应未完整结束，请重试",
    });
  }
  return finalResult;
}

export async function listConversations(
  tenantId: string,
  projectId: string,
  kbId: string,
  pageSize = 50,
): Promise<Page<ConversationSummary>> {
  const response = await apiClient.get<ApiResult<Page<ConversationSummary>>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/conversations`,
    {
      params: { page_size: pageSize },
    },
  );
  return response.data.data;
}

export async function listConversationMessages(
  tenantId: string,
  projectId: string,
  kbId: string,
  conversationId: string,
): Promise<Page<MessageItem>> {
  const response = await apiClient.get<ApiResult<Page<MessageItem>>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/conversations/${conversationId}/messages`,
  );
  return response.data.data;
}
