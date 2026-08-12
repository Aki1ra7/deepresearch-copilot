import { API_BASE_URL } from "./config";
import { ApiError, FALLBACK_ERROR, isUserFacingError } from "./errors";
import type {
  CancelTaskResponse,
  CitationReportManifest,
  ClaimListResponse,
  EvidenceListResponse,
  FileListResponse,
  TaskListResponse,
  TaskPerformance,
  TaskRecord,
  TaskResponse,
  TaskStatus,
  TaskTraceSummary,
  UploadResponse
} from "../types";

function apiUrl(path: string): string {
  return `${API_BASE_URL}${path}`;
}

async function requestJson<T>(input: RequestInfo | URL, init?: RequestInit): Promise<T> {
  const response = await fetch(input, init);
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json")
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    const structuredError =
      typeof payload === "object" && payload && "error" in payload
        ? payload.error
        : null;
    if (isUserFacingError(structuredError)) {
      throw new ApiError(structuredError);
    }
    throw new ApiError({
      ...FALLBACK_ERROR,
      message:
        typeof payload === "object" && payload && "detail" in payload
          ? String(payload.detail)
          : FALLBACK_ERROR.message
    });
  }

  return payload as T;
}

export async function startTask(query: string, threadId: string): Promise<TaskResponse> {
  return requestJson<TaskResponse>(apiUrl("/api/task"), {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify({
      query,
      thread_id: threadId
    })
  });
}

export async function cancelTask(taskId: string): Promise<CancelTaskResponse> {
  return requestJson<CancelTaskResponse>(apiUrl(`/api/tasks/${encodeURIComponent(taskId)}/cancel`), {
    method: "POST"
  });
}

export async function getTask(taskId: string): Promise<TaskRecord> {
  return requestJson<TaskRecord>(apiUrl(`/api/tasks/${encodeURIComponent(taskId)}`));
}

export async function listTasks(
  threadId?: string,
  limit = 20,
  status?: TaskStatus
): Promise<TaskListResponse> {
  const url = new URL(apiUrl("/api/tasks"));
  if (threadId) {
    url.searchParams.set("thread_id", threadId);
  }
  if (status) {
    url.searchParams.set("status", status);
  }
  url.searchParams.set("limit", String(limit));
  return requestJson<TaskListResponse>(url);
}

export async function getTaskPerformance(taskId: string): Promise<TaskPerformance> {
  return requestJson<TaskPerformance>(
    apiUrl(`/api/tasks/${encodeURIComponent(taskId)}/performance`)
  );
}

export async function getTaskTrace(taskId: string): Promise<TaskTraceSummary> {
  return requestJson<TaskTraceSummary>(
    apiUrl(`/api/tasks/${encodeURIComponent(taskId)}/trace`)
  );
}

export async function getTaskEvidence(taskId: string): Promise<EvidenceListResponse> {
  const url = new URL(apiUrl(`/api/tasks/${encodeURIComponent(taskId)}/evidence`));
  url.searchParams.set("limit", "200");
  return requestJson<EvidenceListResponse>(url);
}

export async function getTaskClaims(taskId: string): Promise<ClaimListResponse> {
  const url = new URL(apiUrl(`/api/tasks/${encodeURIComponent(taskId)}/claims`));
  url.searchParams.set("limit", "200");
  return requestJson<ClaimListResponse>(url);
}

export async function getCitationReport(taskId: string): Promise<CitationReportManifest> {
  return requestJson<CitationReportManifest>(
    apiUrl(`/api/tasks/${encodeURIComponent(taskId)}/citation-report`)
  );
}

export async function uploadSessionFiles(
  files: File[],
  threadId: string
): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("thread_id", threadId);
  files.forEach((file) => formData.append("files", file));

  return requestJson<UploadResponse>(apiUrl("/api/upload"), {
    method: "POST",
    body: formData
  });
}

export async function listSessionFiles(path: string): Promise<FileListResponse> {
  const url = new URL(apiUrl("/api/files"));
  url.searchParams.set("path", path);
  return requestJson<FileListResponse>(url);
}

export function getDownloadUrl(path: string): string {
  const url = new URL(apiUrl("/api/download"));
  url.searchParams.set("path", path);
  return url.toString();
}
