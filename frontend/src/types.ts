export type ConnectionState = "connecting" | "connected" | "reconnecting" | "closed";

export type MonitorEventName =
  | "session_created"
  | "tool_start"
  | "assistant_call"
  | "task_result"
  | "task_cancelled"
  | "error"
  | string;

export interface MonitorMessage {
  type: "monitor_event";
  event: MonitorEventName;
  message: string;
  data: Record<string, unknown>;
  task_id?: string | null;
  timestamp: string;
}

export interface UserFacingError {
  code: string;
  message: string;
  suggestion: string;
  retryable: boolean;
  category: string;
}

export interface PongMessage {
  type: "pong";
  message: string;
}

export type SocketMessage = MonitorMessage | PongMessage;

export type TaskStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface TaskArtifact {
  artifact_id: number;
  task_id: string;
  name: string;
  relative_path: string;
  path?: string | null;
  media_type?: string | null;
  size_bytes: number;
  modified_at?: string | null;
  created_at: string;
}

export interface TaskRecord {
  task_id: string;
  thread_id: string;
  query: string;
  status: TaskStatus;
  output_dir?: string | null;
  output_dir_relative?: string | null;
  result?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  error_suggestion?: string | null;
  error_retryable?: boolean | null;
  error_category?: string | null;
  cancellation_requested_at?: string | null;
  queued_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
  updated_at: string;
  artifacts?: TaskArtifact[];
}

export type TaskResponse = TaskRecord;

export interface TaskListResponse {
  tasks: TaskRecord[];
}

export interface TokenUsage {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}

export interface OperationPerformance {
  call_count: number;
  error_count: number;
  total_duration_ms: number;
  average_duration_ms: number;
  p95_duration_ms: number;
  max_duration_ms: number;
}

export interface TaskPerformance {
  task_id: string;
  status: string;
  provider: string;
  model: string;
  queue_wait_seconds: number;
  duration_seconds: number;
  token_usage: TokenUsage;
  model_call_count: number;
  tool_call_counts: Record<string, number>;
  tool_error_counts: Record<string, number>;
  operation_metrics: Record<string, OperationPerformance>;
  estimated_cost?: number | null;
}

export interface TaskTraceSummary {
  task_id: string;
  status: "no_data" | "in_progress" | "completed";
  trace_ids: string[];
  span_count: number;
  error_span_count: number;
  total_duration_ms?: number | null;
  operation_counts: Record<string, number>;
}

export type EvidenceSourceType = "web" | "database" | "knowledge_base" | "uploaded_file";
export type DataOrigin = "public" | "internal" | "user_provided" | "synthetic";
export type ClaimType = "fact" | "inference" | "recommendation";
export type ClaimStatus = "draft" | "supported" | "disputed" | "insufficient_evidence";

export interface EvidenceRecord {
  evidence_id: string;
  task_id: string;
  source_type: EvidenceSourceType;
  data_origin: DataOrigin;
  title: string;
  excerpt: string;
  source_name?: string | null;
  source_url?: string | null;
  source_locator?: string | null;
  source_query?: string | null;
  published_at?: string | null;
  retrieved_at: string;
  credibility_score: number;
  metadata: Record<string, unknown>;
  content_hash?: string | null;
  created_at: string;
}

export interface ClaimCitation {
  evidence_id: string;
  relationship: "supports" | "contradicts" | "context";
  relevance_score: number;
  notes?: string | null;
  claim_id: string;
  task_id: string;
  created_at: string;
}

export interface ClaimRecord {
  claim_id: string;
  task_id: string;
  claim_type: ClaimType;
  text: string;
  status: ClaimStatus;
  confidence_score: number;
  reasoning?: string | null;
  citations: ClaimCitation[];
  created_at: string;
  updated_at: string;
}

export interface EvidenceListResponse {
  task_id: string;
  evidence: EvidenceRecord[];
}

export interface ClaimListResponse {
  task_id: string;
  claims: ClaimRecord[];
}

export interface CitationManifestItem {
  number: number;
  evidence_id: string;
  duplicate_evidence_ids: string[];
  source_type: EvidenceSourceType;
  data_origin: DataOrigin;
  title: string;
  source_url?: string | null;
  quality_score: number;
  quality_components: Record<string, number>;
}

export interface CitationReportManifest {
  task_id: string;
  generated_at: string;
  validation: {
    valid: boolean;
    citation_coverage: number;
    eligible_claim_count: number;
    cited_claim_count: number;
    citation_numbers: number[];
    reference_numbers: number[];
    errors: string[];
  };
  summary: {
    unique_evidence_count: number;
    cited_evidence_count: number;
    duplicate_evidence_count: number;
  };
  citations: CitationManifestItem[];
}

export interface CancelTaskResponse extends TaskRecord {
  cancel_status?: "cancelled" | "cancelling";
}

export interface UploadResponse {
  status: "uploaded" | string;
  files: string[];
}

export interface OutputFile {
  name: string;
  type: "file" | string;
  path: string;
  size: number;
  mtime: number;
}

export interface FileListResponse {
  files?: OutputFile[];
  error?: string;
}

export interface UploadedItem {
  uid: string;
  name: string;
  size: number;
  raw: File;
}
