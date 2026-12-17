import { apiClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import type {
  AnalyticsCatalogData,
  AnalyticsOverviewData,
  ApiResult,
  Text2SqlRequest,
  Text2SqlResult,
} from "@/api/types";

export type { AnalyticsOverviewData } from "@/api/types";
export type DashboardData = components["schemas"]["Dashboard"];
export type BusinessReportData = components["schemas"]["BusinessReport"];
export type ReportLibraryData = components["schemas"]["ReportLibrary"];
export type InsightsData = components["schemas"]["Insights"];
export type InsightFeedback = components["schemas"]["Feedback"];

export async function listAnalyticsViews(
  tenantId: string,
  projectId: string,
): Promise<AnalyticsCatalogData> {
  const response = await apiClient.get<ApiResult<AnalyticsCatalogData>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/views`,
  );
  return response.data.data;
}

export async function getAnalyticsOverview(
  tenantId: string,
  projectId: string,
): Promise<AnalyticsOverviewData> {
  const response = await apiClient.get<ApiResult<AnalyticsOverviewData>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/overview`,
  );
  return response.data.data;
}

export async function runText2Sql(
  tenantId: string,
  projectId: string,
  payload: Text2SqlRequest,
): Promise<Text2SqlResult> {
  const response = await apiClient.post<ApiResult<Text2SqlResult>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/text2sql`,
    payload,
  );
  return response.data.data;
}

export async function getDashboard(
  tenantId: string,
  projectId: string,
  params?: { start?: string; end?: string },
): Promise<DashboardData> {
  const response = await apiClient.get<ApiResult<DashboardData>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/dashboard`,
    { params },
  );
  return response.data.data;
}

export async function listReports(
  tenantId: string,
  projectId: string,
  offset = 0,
): Promise<ReportLibraryData> {
  const response = await apiClient.get<ApiResult<ReportLibraryData>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/reports`,
    { params: { offset } },
  );
  return response.data.data;
}

export async function generateReport(
  tenantId: string,
  projectId: string,
  payload: { kind: BusinessReportData["kind"]; end: string; request_id: string },
): Promise<BusinessReportData> {
  const response = await apiClient.post<ApiResult<BusinessReportData>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/reports`,
    payload,
  );
  return response.data.data;
}

export async function toggleReportSchedule(
  tenantId: string,
  projectId: string,
  kind: BusinessReportData["kind"],
  enabled: boolean | string | number,
): Promise<void> {
  await apiClient.put(
    `/tenants/${tenantId}/projects/${projectId}/analytics/reports/schedule/${kind}`,
    null,
    { params: { enabled } },
  );
}

export async function advanceReport(
  tenantId: string,
  projectId: string,
  reportId: string,
  action: "review" | "publish",
): Promise<void> {
  await apiClient.post(
    `/tenants/${tenantId}/projects/${projectId}/analytics/reports/${reportId}/${action}`,
  );
}

export async function exportReportBlob(
  tenantId: string,
  projectId: string,
  reportId: string,
  ext: string,
): Promise<Blob> {
  const response = await apiClient.get<Blob>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/reports/${reportId}/export/${ext}`,
    { responseType: "blob" },
  );
  return response.data;
}

export async function getInsights(
  tenantId: string,
  projectId: string,
): Promise<InsightsData> {
  const response = await apiClient.get<ApiResult<InsightsData>>(
    `/tenants/${tenantId}/projects/${projectId}/analytics/insights`,
  );
  return response.data.data;
}

export async function postInsightDecision(
  tenantId: string,
  projectId: string,
  suffix: string,
  body?: InsightFeedback,
): Promise<void> {
  await apiClient.post(
    `/tenants/${tenantId}/projects/${projectId}/analytics/insights/decisions${suffix}`,
    body,
  );
}
