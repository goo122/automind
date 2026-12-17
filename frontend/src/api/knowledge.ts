import { apiClient, createIdempotencyKey, etagForRevision } from "@/api/client";
import type {
  ApiResult,
  ChunkDetail,
  CreateIndexRebuildRequest,
  CreateKnowledgeBaseRequest,
  DocumentDetail,
  DocumentUploadResult,
  DocumentVersionSummary,
  IndexRebuildDetail,
  JobSummary,
  KnowledgeBaseDetail,
  OcrReviewDecisionRequest,
  InspectionPreview,
  OcrReviewItem,
  Page,
  SimulateOcrReviewRequest,
} from "@/api/types";

export interface DocumentFilterParams {
  category?: string;
  tag?: string;
  status?: string;
  cursor?: string | null;
  pageSize?: number;
}

export interface UploadDocumentParams {
  file: File;
  title?: string;
  displayName?: string;
  category?: string;
  tags?: string[];
  effectiveFrom?: string | null;
  effectiveTo?: string | null;
  idempotencyKey?: string;
  onProgress?: (percent: number) => void;
}

export async function listKnowledgeBases(
  tenantId: string,
  projectId: string,
  cursor?: string | null,
): Promise<Page<KnowledgeBaseDetail>> {
  const response = await apiClient.get<ApiResult<Page<KnowledgeBaseDetail>>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases`,
    {
      params: { cursor: cursor ?? undefined, page_size: 50 },
    },
  );
  return response.data.data;
}

export async function createKnowledgeBase(
  tenantId: string,
  projectId: string,
  payload: CreateKnowledgeBaseRequest,
): Promise<KnowledgeBaseDetail> {
  const response = await apiClient.post<ApiResult<KnowledgeBaseDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases`,
    payload,
    {
      headers: { "Idempotency-Key": createIdempotencyKey() },
    },
  );
  return response.data.data;
}

export async function listDocuments(
  tenantId: string,
  projectId: string,
  kbId: string,
  filters: DocumentFilterParams = {},
): Promise<Page<DocumentDetail>> {
  const response = await apiClient.get<ApiResult<Page<DocumentDetail>>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/documents`,
    {
      params: {
        category: filters.category || undefined,
        tag: filters.tag || undefined,
        status: filters.status || undefined,
        cursor: filters.cursor ?? undefined,
        page_size: filters.pageSize ?? 50,
      },
    },
  );
  return response.data.data;
}

export async function getDocument(
  tenantId: string,
  projectId: string,
  documentId: string,
): Promise<DocumentDetail> {
  const response = await apiClient.get<ApiResult<DocumentDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/documents/${documentId}`,
  );
  return response.data.data;
}

export async function listDocumentVersions(
  tenantId: string,
  projectId: string,
  documentId: string,
): Promise<Page<DocumentVersionSummary>> {
  const response = await apiClient.get<ApiResult<Page<DocumentVersionSummary>>>(
    `/tenants/${tenantId}/projects/${projectId}/documents/${documentId}/versions`,
  );
  return response.data.data;
}

function buildUploadFormData(params: UploadDocumentParams, includeTitle: boolean): FormData {
  const form = new FormData();
  form.append("file", params.file);
  if (includeTitle && params.title?.trim()) {
    form.append("title", params.title.trim());
  }
  if (params.displayName?.trim()) {
    form.append("display_name", params.displayName.trim());
  }
  if (params.category?.trim()) {
    form.append("category", params.category.trim());
  }
  if (params.tags) {
    for (const tag of params.tags) {
      const cleaned = tag.trim();
      if (cleaned) {
        form.append("tags", cleaned);
      }
    }
  }
  if (params.effectiveFrom) {
    form.append("effective_from", params.effectiveFrom);
  }
  if (params.effectiveTo) {
    form.append("effective_to", params.effectiveTo);
  }
  return form;
}

export async function uploadDocument(
  tenantId: string,
  projectId: string,
  kbId: string,
  params: UploadDocumentParams,
): Promise<DocumentUploadResult> {
  const form = buildUploadFormData(params, true);
  const response = await apiClient.post<ApiResult<DocumentUploadResult>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/documents`,
    form,
    {
      headers: {
        "Idempotency-Key": params.idempotencyKey ?? createIdempotencyKey(),
      },
      onUploadProgress: (evt) => {
        if (params.onProgress && evt.total && evt.total > 0) {
          params.onProgress(Math.min(100, Math.round((evt.loaded * 100) / evt.total)));
        }
      },
    },
  );
  return response.data.data;
}

export async function uploadDocumentVersion(
  tenantId: string,
  projectId: string,
  documentId: string,
  revision: number,
  params: UploadDocumentParams,
): Promise<DocumentUploadResult> {
  const form = buildUploadFormData(params, false);
  const response = await apiClient.post<ApiResult<DocumentUploadResult>>(
    `/tenants/${tenantId}/projects/${projectId}/documents/${documentId}/versions`,
    form,
    {
      headers: {
        "If-Match": etagForRevision(revision),
        "Idempotency-Key": params.idempotencyKey ?? createIdempotencyKey(),
      },
      onUploadProgress: (evt) => {
        if (params.onProgress && evt.total && evt.total > 0) {
          params.onProgress(Math.min(100, Math.round((evt.loaded * 100) / evt.total)));
        }
      },
    },
  );
  return response.data.data;
}

export async function withdrawDocument(
  tenantId: string,
  projectId: string,
  documentId: string,
  revision: number,
): Promise<void> {
  await apiClient.delete(`/tenants/${tenantId}/projects/${projectId}/documents/${documentId}`, {
    headers: {
      "If-Match": etagForRevision(revision),
      "Idempotency-Key": createIdempotencyKey(),
    },
  });
}

export async function getJob(
  tenantId: string,
  projectId: string,
  jobId: string,
): Promise<JobSummary> {
  const response = await apiClient.get<ApiResult<JobSummary>>(
    `/tenants/${tenantId}/projects/${projectId}/jobs/${jobId}`,
  );
  return response.data.data;
}

export async function retryJob(
  tenantId: string,
  projectId: string,
  jobId: string,
): Promise<JobSummary> {
  const response = await apiClient.post<ApiResult<JobSummary>>(
    `/tenants/${tenantId}/projects/${projectId}/jobs/${jobId}/retry`,
    undefined,
    {
      headers: {
        "Idempotency-Key": createIdempotencyKey(),
      },
    },
  );
  return response.data.data;
}

export async function getChunk(
  tenantId: string,
  projectId: string,
  documentId: string,
  versionId: string,
  chunkId: string,
): Promise<ChunkDetail> {
  const response = await apiClient.get<ApiResult<ChunkDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/documents/${documentId}/versions/${versionId}/chunks/${chunkId}`,
  );
  return response.data.data;
}

export async function createIndexRebuild(
  tenantId: string,
  projectId: string,
  kbId: string,
  payload: CreateIndexRebuildRequest,
): Promise<IndexRebuildDetail> {
  const response = await apiClient.post<ApiResult<IndexRebuildDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/index-rebuilds`,
    payload,
    {
      headers: {
        "Idempotency-Key": createIdempotencyKey(),
      },
    },
  );
  return response.data.data;
}

export async function getIndexRebuild(
  tenantId: string,
  projectId: string,
  kbId: string,
  rebuildId: string,
): Promise<IndexRebuildDetail> {
  const response = await apiClient.get<ApiResult<IndexRebuildDetail>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/index-rebuilds/${rebuildId}`,
  );
  return response.data.data;
}

export async function reviewInspection(review: OcrReviewItem, confirmation?: InspectionPreview) {
  const { tenant_id, project_id, kb_id, id } = review;
  const response = await apiClient.post<ApiResult<InspectionPreview>>(
    `/tenants/${tenant_id}/projects/${project_id}/knowledge-bases/${kb_id}/ocr-reviews/${id}/inspection`,
    confirmation ?? null,
  );
  return response.data.data;
}

export async function listOcrReviews(
  tenantId: string,
  projectId: string,
  kbId: string,
): Promise<Page<OcrReviewItem>> {
  const response = await apiClient.get<ApiResult<Page<OcrReviewItem>>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/ocr-reviews`,
  );
  return response.data.data;
}

export async function simulateOcrReview(
  tenantId: string,
  projectId: string,
  kbId: string,
  payload: Partial<SimulateOcrReviewRequest> = {},
): Promise<OcrReviewItem> {
  const body: SimulateOcrReviewRequest = {
    title: payload.title ?? "扫描版车况查定评估单（待复核）",
    confidence: payload.confidence ?? 0.68,
    document_id: payload.document_id ?? null,
    extracted_text: payload.extracted_text ?? null,
  };
  const response = await apiClient.post<ApiResult<OcrReviewItem>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/ocr-reviews/simulate`,
    body,
  );
  return response.data.data;
}

export async function decideOcrReview(
  tenantId: string,
  projectId: string,
  kbId: string,
  reviewId: string,
  payload: OcrReviewDecisionRequest,
): Promise<OcrReviewItem> {
  const response = await apiClient.post<ApiResult<OcrReviewItem>>(
    `/tenants/${tenantId}/projects/${projectId}/knowledge-bases/${kbId}/ocr-reviews/${reviewId}/decision`,
    payload,
  );
  return response.data.data;
}
