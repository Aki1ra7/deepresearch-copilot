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

export interface PongMessage {
  type: "pong";
  message: string;
}

export type SocketMessage = MonitorMessage | PongMessage;

export type TaskStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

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
  cancellation_requested_at?: string | null;
  queued_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export type TaskResponse = TaskRecord;

export interface TaskListResponse {
  tasks: TaskRecord[];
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
