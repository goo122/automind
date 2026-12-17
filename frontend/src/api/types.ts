import type { components, paths } from "@/api/generated/schema";

export type Schema = components["schemas"];

export type ApiErrorPayload = Schema["ApiError"];
export type ErrorDetail = Schema["ErrorDetail"];

export type LoginRequest = Schema["LoginRequest"];
export type AuthTokenData = Schema["AuthTokenData"];
export type ChangePasswordRequest = Schema["ChangePasswordRequest"];
export type MeData = Schema["MeData"];
export type UserSummary = Schema["UserSummary"];
export type ProbeData = Schema["ProbeData"];

export type TenantSummary = Schema["TenantSummary"];
export type TenantDetail = Schema["TenantDetail"];
export type ProjectDetail = Schema["ProjectDetail"];
export type CreateProjectRequest = Schema["CreateProjectRequest"];

export type TenantMemberItem = Schema["TenantMemberItem"];
export type UpsertTenantMemberRequest = Schema["UpsertTenantMemberRequest"];
export type ProjectMemberItem = Schema["ProjectMemberItem"];
export type UpsertProjectMemberRequest = Schema["UpsertProjectMemberRequest"];

export type KnowledgeBaseDetail = Schema["KnowledgeBaseDetail"];
export type CreateKnowledgeBaseRequest = Schema["CreateKnowledgeBaseRequest"];
export type DocumentDetail = Schema["DocumentDetail"];
export type DocumentVersionSummary = Schema["DocumentVersionSummary"];
export type DocumentUploadResult = Schema["DocumentUploadResult"];
export type JobSummary = Schema["JobSummary"];
export type ChunkDetail = Schema["ChunkDetail"];
export type IndexRebuildDetail = Schema["IndexRebuildDetail"];
export type CreateIndexRebuildRequest = Schema["CreateIndexRebuildRequest"];

export type QueryBody = Schema["QueryBody"];
export type QueryFiltersInput = Schema["QueryFiltersInput"];
export type QueryData = Schema["QueryData"];
export type AnswerMode = NonNullable<QueryBody["answer_mode"]>;
export type AnswerSource = NonNullable<QueryData["answer_source"]>;
export type CitationItem = Schema["CitationItem"];
export type ConversationSummary = Schema["ConversationSummary"];
export type MessageItem = Schema["MessageItem"];

export type ModelProfileSummary = Schema["ModelProfileSummary"];
export type ProjectAiSettingsDetail = Schema["ProjectAiSettingsDetail"];
export type UpdateProjectAiSettingsRequest = Schema["UpdateProjectAiSettingsRequest"];
export type TenantUsageSummary = Schema["TenantUsageSummary"];

export type AuditEventItem = Schema["AuditEventItem"];

export type OcrReviewItem = Schema["OcrReviewItem"];
export type InspectionPreview = Schema["InspectionPreview-Output"];
export type SimulateOcrReviewRequest = Schema["SimulateOcrReviewRequest"];
export type OcrReviewDecisionRequest = Schema["OcrReviewDecisionRequest"];

export type AnalyticsViewSpec = Schema["AnalyticsViewSpec"];
export type AnalyticsCatalogData = Schema["AnalyticsCatalogData"];
export type AnalyticsOverviewData = Schema["AnalyticsOverviewData"];
export type Text2SqlRequest = Schema["Text2SqlRequest"];
export type Text2SqlResult = Schema["Text2SqlResult"];

export type ToolSpec = Schema["ToolSpec"];
export type AgentRunRequest = Schema["AgentRunRequest"];
export type AgentRunResponse = Schema["AgentRunResponse"];
export type ApprovalItem = Schema["ApprovalItem"];
export type ApprovalDecisionRequest = Schema["ApprovalDecisionRequest"];
export type WorkOrderItem = Schema["WorkOrderItem"];

export type MetaProbeResponse =
  paths["/api/v1/meta/probe"]["get"]["responses"]["200"]["content"]["application/json"];

export interface OidcConfigData {
  enabled: boolean;
  provider_name: string;
  display_name: string;
}

export interface OidcAuthorizeData {
  authorization_url: string;
  state: string;
}

export interface OidcCallbackRequest {
  state: string;
  code?: string | null;
  id_token?: string | null;
}

export interface DependencyCheck {
  ok: boolean;
  detail: string;
}

export interface ReadyStatus {
  status: string;
  database: DependencyCheck;
  storage: DependencyCheck;
}

export interface ApiResult<T> {
  data: T;
  request_id: string;
}

export interface Page<T> {
  items: T[];
  next_cursor?: string | null;
}

export interface RequestMeta {
  scopeEpoch?: number;
  tenantId?: string | null;
  projectId?: string | null;
  skipAuthRefresh?: boolean;
  requireScopeMatch?: boolean;
}

export class ApiRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;
  readonly details: Record<string, unknown> | null;
  readonly isStaleScope: boolean;
  readonly isAborted: boolean;

  constructor(params: {
    status: number;
    code: string;
    message: string;
    requestId?: string;
    details?: Record<string, unknown> | null;
    isStaleScope?: boolean;
    isAborted?: boolean;
  }) {
    super(params.message);
    this.name = "ApiRequestError";
    this.status = params.status;
    this.code = params.code;
    this.requestId = params.requestId ?? "-";
    this.details = params.details ?? null;
    this.isStaleScope = Boolean(params.isStaleScope);
    this.isAborted = Boolean(params.isAborted);
  }
}
