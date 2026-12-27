/**
 * Phase C1: Typed REST Client for the Phase B1–B5 FastAPI Research Backend.
 * Connects to NEXT_PUBLIC_API_BASE_URL (default: http://127.0.0.1:8000).
 */

import type {
  ApiErrorEnvelope,
  ApiReportExportResponse,
  CleaningPlanSpec,
  CleaningRecommendation,
  DatasetPreviewPage,
  DatasetSession,
  DescriptiveAnalysisRequest,
  DescriptiveAnalysisResult,
  ExportReportApiRequest,
  HealthResponse,
  MethodRecommendationResponse,
  PreparationResult,
  SessionVersionsResponse,
  StatisticalExecutionRequest,
  StatisticalExecutionResponse,
  UserSelectionSpec,
} from '@/types/research';

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000';

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  const base = configured && configured.length > 0 ? configured : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, '');
}

export class ResearchApiError extends Error {
  public readonly status: number;
  public readonly code: string;
  public readonly details?: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = 'ResearchApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }

  get isIntegrityConflict(): boolean {
    return this.status === 409;
  }

  get isValidationError(): boolean {
    return this.status === 422;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isUnsupportedMediaType(): boolean {
    return this.status === 415;
  }
}

async function parseErrorResponse(response: Response): Promise<ResearchApiError> {
  let code = `HTTP_${response.status}`;
  let message = response.statusText || `Request failed with status ${response.status}`;
  let details: unknown;

  try {
    const contentType = response.headers.get('content-type') ?? '';
    if (contentType.includes('application/json')) {
      const payload = (await response.json()) as ApiErrorEnvelope;
      if (payload.error) {
        code = payload.error.code || code;
        message = payload.error.message || message;
        details = payload.error.details;
      } else if (typeof payload.detail === 'string') {
        message = payload.detail;
      } else if (payload.detail !== undefined) {
        details = payload.detail;
      }
    } else {
      const text = await response.text();
      if (text.trim().length > 0) {
        message = text.trim();
      }
    }
  } catch {
    // Keep HTTP status fallback message if body cannot be parsed
  }

  return new ResearchApiError(response.status, code, message, details);
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
  baseUrl: string = getApiBaseUrl()
): Promise<T> {
  const url = `${baseUrl}${path.startsWith('/') ? path : `/${path}`}`;
  const response = await fetch(url, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init.headers ?? {}),
    },
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  return (await response.json()) as T;
}

// ---------------------------------------------------------------------------
// System & Session Endpoints (B1)
// ---------------------------------------------------------------------------

export function checkHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/health', { method: 'GET', signal });
}

export interface CreateSessionUploadOptions {
  datasetTitle?: string;
  sheetName?: string | number;
  signal?: AbortSignal;
}

export async function createSessionFromUpload(
  file: File,
  options: CreateSessionUploadOptions = {}
): Promise<DatasetSession> {
  const formData = new FormData();
  formData.append('file', file, file.name);

  if (options.datasetTitle && options.datasetTitle.trim().length > 0) {
    formData.append('dataset_title', options.datasetTitle.trim());
  }
  if (options.sheetName !== undefined && String(options.sheetName).trim().length > 0) {
    formData.append('sheet_name', String(options.sheetName).trim());
  }

  return requestJson<DatasetSession>('/sessions', {
    method: 'POST',
    body: formData,
    signal: options.signal,
  });
}

export function getSession(sessionId: string, signal?: AbortSignal): Promise<DatasetSession> {
  return requestJson<DatasetSession>(`/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'GET',
    signal,
  });
}

export interface PreviewPaginationParams {
  offset?: number;
  limit?: number;
  signal?: AbortSignal;
}

export function getSessionPreview(
  sessionId: string,
  params: PreviewPaginationParams = {}
): Promise<DatasetPreviewPage> {
  const search = new URLSearchParams();
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  const query = search.toString();
  const suffix = query.length > 0 ? `?${query}` : '';

  return requestJson<DatasetPreviewPage>(
    `/sessions/${encodeURIComponent(sessionId)}/preview${suffix}`,
    {
      method: 'GET',
      signal: params.signal,
    }
  );
}

export function updateSessionSelection(
  sessionId: string,
  selection: UserSelectionSpec,
  signal?: AbortSignal
): Promise<DatasetSession> {
  return requestJson<DatasetSession>(`/sessions/${encodeURIComponent(sessionId)}/select`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(selection),
    signal,
  });
}

// ---------------------------------------------------------------------------
// Data Preparation & Immutable Version Lineage Endpoints (B2)
// ---------------------------------------------------------------------------

export function listSessionVersions(
  sessionId: string,
  signal?: AbortSignal
): Promise<SessionVersionsResponse> {
  return requestJson<SessionVersionsResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/versions`,
    {
      method: 'GET',
      signal,
    }
  );
}

export function getCleaningRecommendations(
  sessionId: string,
  signal?: AbortSignal
): Promise<CleaningRecommendation> {
  return requestJson<CleaningRecommendation>(
    `/sessions/${encodeURIComponent(sessionId)}/prepare/recommend`,
    {
      method: 'GET',
      signal,
    }
  );
}

export function applyCleaningPlan(
  sessionId: string,
  plan: CleaningPlanSpec,
  signal?: AbortSignal
): Promise<PreparationResult> {
  return requestJson<PreparationResult>(`/sessions/${encodeURIComponent(sessionId)}/prepare`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(plan),
    signal,
  });
}

export function rollbackSessionVersion(
  sessionId: string,
  targetVersionId: string,
  signal?: AbortSignal
): Promise<DatasetSession> {
  return requestJson<DatasetSession>(`/sessions/${encodeURIComponent(sessionId)}/rollback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ target_version_id: targetVersionId }),
    signal,
  });
}

// ---------------------------------------------------------------------------
// Descriptive & Inferential Statistical Analysis Endpoints (B3 & B4)
// ---------------------------------------------------------------------------

export function runDescriptiveAnalysis(
  sessionId: string,
  request: DescriptiveAnalysisRequest = {},
  signal?: AbortSignal
): Promise<DescriptiveAnalysisResult> {
  return requestJson<DescriptiveAnalysisResult>(
    `/sessions/${encodeURIComponent(sessionId)}/descriptive`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
      signal,
    }
  );
}

export function getInferentialRecommendations(
  sessionId: string,
  researchQuestion = '',
  signal?: AbortSignal
): Promise<MethodRecommendationResponse> {
  const search = new URLSearchParams();
  if (researchQuestion.trim().length > 0) {
    search.set('research_question', researchQuestion.trim());
  }
  const query = search.toString();
  const suffix = query.length > 0 ? `?${query}` : '';

  return requestJson<MethodRecommendationResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/analysis/recommend${suffix}`,
    {
      method: 'GET',
      signal,
    }
  );
}

export function executeInferentialMethods(
  sessionId: string,
  request: StatisticalExecutionRequest,
  signal?: AbortSignal
): Promise<StatisticalExecutionResponse> {
  return requestJson<StatisticalExecutionResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/inferential`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
      signal,
    }
  );
}

// ---------------------------------------------------------------------------
// Reproducible Report Export & Verified Artifact Download Endpoints (B5)
// ---------------------------------------------------------------------------

export function exportResearchReport(
  sessionId: string,
  request: ExportReportApiRequest,
  signal?: AbortSignal
): Promise<ApiReportExportResponse> {
  return requestJson<ApiReportExportResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/export`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
      signal,
    }
  );
}

export interface DownloadedArtifact {
  blob: Blob;
  filename: string;
  contentType: string;
  sha256Checksum: string | null;
}

function extractFilenameFromDisposition(headerValue: string | null, fallback: string): string {
  if (!headerValue) {
    return fallback;
  }
  const match = /filename="?([^";]+)"?/i.exec(headerValue);
  return match?.[1]?.trim() || fallback;
}

export async function downloadExportedArtifact(
  sessionId: string,
  artifactId: string,
  signal?: AbortSignal
): Promise<DownloadedArtifact> {
  const url = `${getApiBaseUrl()}/sessions/${encodeURIComponent(sessionId)}/exports/${encodeURIComponent(artifactId)}`;
  const response = await fetch(url, { method: 'GET', signal });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  const blob = await response.blob();
  const contentType = response.headers.get('content-type') ?? 'application/octet-stream';
  const sha256Checksum = response.headers.get('x-checksum-sha256');
  const filename = extractFilenameFromDisposition(
    response.headers.get('content-disposition'),
    artifactId
  );

  return { blob, filename, contentType, sha256Checksum };
}

export async function triggerBrowserArtifactDownload(
  sessionId: string,
  artifactId: string,
  fallbackFilename?: string
): Promise<DownloadedArtifact> {
  const downloaded = await downloadExportedArtifact(sessionId, artifactId);
  const saveName = fallbackFilename || downloaded.filename;
  const objectUrl = URL.createObjectURL(downloaded.blob);
  try {
    const anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = saveName;
    anchor.style.display = 'none';
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
  return downloaded;
}

// ---------------------------------------------------------------------------
// Live Warehouse Discovery & Session Creation Endpoints (v1.1)
// ---------------------------------------------------------------------------

export async function discoverWarehouses(
  payload: import('@/types/research').WarehouseDiscoverRequest,
  signal?: AbortSignal
): Promise<import('@/types/research').DiscoveryResponse> {
  const response = await fetch(`${getApiBaseUrl()}/api/warehouses/discover`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as import('@/types/research').DiscoveryResponse;
}

export async function createSessionFromWarehouse(
  payload: import('@/types/research').CreateWarehouseSessionRequest,
  signal?: AbortSignal
): Promise<import('@/types/research').DatasetSession> {
  const response = await fetch(`${getApiBaseUrl()}/api/sessions/from-warehouse`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as import('@/types/research').DatasetSession;
}

