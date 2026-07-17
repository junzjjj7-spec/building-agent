// api/client.ts
// ===============
// 对 pipeline_v2 FastAPI 薄封装的调用封装。不做业务逻辑，只做
// HTTP 编解码 + 错误归一化——真正的计分/重建逻辑都在后端的纯函数里
// （rebuild_from_canonical / score_assessment），前端不重复实现。

import type {
  Answers,
  JobAccepted,
  JobStatusResponse,
  ProcessDocumentRequest,
  RebuildResult,
  ScoreResult,
  SmeQuestionnaire,
} from './types'

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

export class ApiError extends Error {
  status: number
  detail: unknown

  constructor(status: number, detail: unknown) {
    super(typeof detail === 'string' ? detail : JSON.stringify(detail))
    this.status = status
    this.detail = detail
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE_URL}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  const body = await resp.json().catch(() => null)
  if (!resp.ok) {
    throw new ApiError(resp.status, body?.detail ?? body ?? resp.statusText)
  }
  return body as T
}

export function listDocuments(): Promise<{ document_ids: string[] }> {
  return request('/documents')
}

export function processDocument(req: ProcessDocumentRequest): Promise<JobAccepted> {
  return request('/documents/process', {
    method: 'POST',
    body: JSON.stringify(req),
  })
}

export function getJobStatus(jobId: string): Promise<JobStatusResponse> {
  return request(`/jobs/${encodeURIComponent(jobId)}`)
}

export function getCanonicalModel(documentId: string): Promise<Record<string, unknown>> {
  return request(`/documents/${encodeURIComponent(documentId)}/canonical_model`)
}

export function getQuestionnaire(documentId: string): Promise<SmeQuestionnaire> {
  return request(`/documents/${encodeURIComponent(documentId)}/questionnaire`)
}

export function rebuild(
  documentId: string,
  canonicalModel: Record<string, unknown> | null,
): Promise<RebuildResult> {
  return request(`/documents/${encodeURIComponent(documentId)}/rebuild`, {
    method: 'POST',
    body: JSON.stringify({ canonical_model: canonicalModel }),
  })
}

export function submitScore(documentId: string, answers: Answers): Promise<ScoreResult> {
  return request(`/documents/${encodeURIComponent(documentId)}/score`, {
    method: 'POST',
    body: JSON.stringify({ answers }),
  })
}
