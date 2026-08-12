import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cancelTask,
  getTask,
  listSessionFiles,
  listTasks,
  startTask,
  uploadSessionFiles
} from "../lib/api";
import { WS_BASE_URL } from "../lib/config";
import { isUserFacingError, taskError, toUserFacingError } from "../lib/errors";
import { createThreadId, getStoredThreadId, storeThreadId } from "../lib/thread";
import type {
  ConnectionState,
  MonitorMessage,
  OutputFile,
  SocketMessage,
  TaskRecord,
  TaskStatus,
  UserFacingError,
  UploadedItem
} from "../types";

const MAX_EVENTS = 120;

function extractString(data: Record<string, unknown>, key: string): string | null {
  const value = data[key];
  return typeof value === "string" ? value : null;
}

export function useDeepAgentSession() {
  const socketRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | undefined>(undefined);
  const heartbeatTimerRef = useRef<number | undefined>(undefined);
  const uploadedNameSetRef = useRef<Set<string>>(new Set());
  const taskIdRef = useRef("");
  const [threadId, setThreadId] = useState(getStoredThreadId);
  const [taskId, setTaskId] = useState("");
  const [taskStatus, setTaskStatus] = useState<TaskStatus | "idle">("idle");
  const [connectionState, setConnectionState] = useState<ConnectionState>("connecting");
  const [events, setEvents] = useState<MonitorMessage[]>([]);
  const [files, setFiles] = useState<OutputFile[]>([]);
  const [sessionPath, setSessionPath] = useState("");
  const [result, setResult] = useState("");
  const [lastError, setLastError] = useState("");
  const [lastErrorDetail, setLastErrorDetail] = useState<UserFacingError | null>(null);
  const [lastPongAt, setLastPongAt] = useState("");
  const [isRunning, setIsRunning] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadedItems, setUploadedItems] = useState<UploadedItem[]>([]);

  const clearSocketTimers = useCallback(() => {
    if (reconnectTimerRef.current) {
      window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = undefined;
    }
    if (heartbeatTimerRef.current) {
      window.clearInterval(heartbeatTimerRef.current);
      heartbeatTimerRef.current = undefined;
    }
  }, []);

  const applyTaskRecord = useCallback((task: TaskRecord) => {
    taskIdRef.current = task.task_id;
    setTaskId(task.task_id);
    setTaskStatus(task.status);
    if (task.output_dir) {
      setSessionPath(task.output_dir);
    }

    if (task.status === "queued" || task.status === "running") {
      setIsRunning(true);
      return;
    }

    setIsRunning(false);
    setIsCancelling(false);
    if (task.status === "succeeded") {
      setResult(task.result || "任务执行完成");
      setLastError("");
      setLastErrorDetail(null);
    } else if (task.status === "failed") {
      const userError = taskError(task);
      setLastError(userError.message);
      setLastErrorDetail(userError);
    } else if (task.status === "cancelled") {
      setResult((previous) => previous || "任务已取消");
    }
  }, []);

  const resetSession = useCallback(() => {
    const nextThreadId = createThreadId();
    storeThreadId(nextThreadId);
    setThreadId(nextThreadId);
    taskIdRef.current = "";
    setTaskId("");
    setTaskStatus("idle");
    setEvents([]);
    setFiles([]);
    setSessionPath("");
    setResult("");
    setLastError("");
    setLastErrorDetail(null);
    setUploadedItems([]);
    uploadedNameSetRef.current.clear();
    setIsRunning(false);
    setIsCancelling(false);
  }, []);

  const refreshFiles = useCallback(async () => {
    if (!sessionPath) {
      return;
    }

    const response = await listSessionFiles(sessionPath);
    if (response.error) {
      throw new Error(response.error);
    }
    setFiles(response.files || []);
  }, [sessionPath]);

  useEffect(() => {
    let disposed = false;

    function connect() {
      clearSocketTimers();
      const hadSocket = Boolean(socketRef.current);
      socketRef.current?.close();
      setConnectionState(hadSocket ? "reconnecting" : "connecting");

      const socket = new WebSocket(`${WS_BASE_URL}/ws/${encodeURIComponent(threadId)}`);
      socketRef.current = socket;

      socket.onopen = () => {
        if (disposed) {
          return;
        }
        setConnectionState("connected");
        setLastError("");
        setLastErrorDetail(null);
        heartbeatTimerRef.current = window.setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send("ping");
          }
        }, 25000);
      };

      socket.onmessage = (event) => {
        if (socketRef.current !== socket) {
          return;
        }
        try {
          const payload = JSON.parse(event.data) as SocketMessage;
          if (payload.type === "pong") {
            setLastPongAt(new Date().toISOString());
            return;
          }

          if (payload.type !== "monitor_event") {
            return;
          }

          if (payload.task_id && taskIdRef.current && payload.task_id !== taskIdRef.current) {
            return;
          }

          setEvents((previous) => [...previous, payload].slice(-MAX_EVENTS));

          if (payload.event === "session_created") {
            const path = extractString(payload.data, "path");
            if (path) {
              setSessionPath(path);
            }
          }

          if (payload.event === "task_result") {
            const finalResult = extractString(payload.data, "result");
            setResult(finalResult || payload.message);
            setIsRunning(false);
            setIsCancelling(false);
            setTaskStatus("succeeded");
          }

          if (payload.event === "task_cancelled") {
            setResult((previous) => previous || payload.message);
            setIsRunning(false);
            setIsCancelling(false);
            setTaskStatus("cancelled");
          }

          if (payload.event === "error") {
            const structured = payload.data.error;
            const userError = isUserFacingError(structured)
              ? structured
              : toUserFacingError(payload.message, {
                  code: "TASK_EXECUTION_FAILED",
                  suggestion: "可以重新执行；若问题持续出现，请记录 Task ID。"
                });
            setLastError(userError.message);
            setLastErrorDetail(userError);
            setIsRunning(false);
            setIsCancelling(false);
            setTaskStatus("failed");
          }
        } catch (error) {
          const userError = toUserFacingError(error, {
            code: "WEBSOCKET_MESSAGE_INVALID",
            message: "实时消息解析失败。",
            suggestion: "请刷新页面重新建立连接。",
            category: "connection"
          });
          setLastError(userError.message);
          setLastErrorDetail(userError);
        }
      };

      socket.onerror = () => {
        if (!disposed && socketRef.current === socket) {
          const userError: UserFacingError = {
            code: "BACKEND_DISCONNECTED",
            message: "实时连接中断，当前无法接收任务进度。",
            suggestion: "请确认后端已启动；恢复后页面会自动重连。",
            retryable: true,
            category: "connection"
          };
          setLastError(userError.message);
          setLastErrorDetail(userError);
        }
      };

      socket.onclose = () => {
        if (socketRef.current !== socket) {
          return;
        }
        clearSocketTimers();
        if (disposed) {
          setConnectionState("closed");
          return;
        }
        setConnectionState("reconnecting");
        reconnectTimerRef.current = window.setTimeout(connect, 2000);
      };
    }

    connect();

    return () => {
      disposed = true;
      clearSocketTimers();
      socketRef.current?.close();
    };
  }, [clearSocketTimers, threadId]);

  useEffect(() => {
    let disposed = false;
    listTasks(threadId, 1)
      .then((response) => {
        if (!disposed && response.tasks.length > 0) {
          applyTaskRecord(response.tasks[0]);
        }
      })
      .catch(() => {
        // 初次启动或 MySQL 尚未就绪时由后续提交动作展示明确错误。
      });
    return () => {
      disposed = true;
    };
  }, [applyTaskRecord, threadId]);

  useEffect(() => {
    if (!taskId || !isRunning) {
      return;
    }

    let disposed = false;
    const refreshTask = () => {
      getTask(taskId)
        .then((task) => {
          if (!disposed) {
            applyTaskRecord(task);
          }
        })
        .catch((error: unknown) => {
          if (!disposed) {
            const userError = toUserFacingError(error, {
              message: "任务状态刷新失败。",
              suggestion: "请检查后端连接，恢复后系统会继续刷新。"
            });
            setLastError(userError.message);
            setLastErrorDetail(userError);
          }
        });
    };

    refreshTask();
    const timer = window.setInterval(refreshTask, 2000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [applyTaskRecord, isRunning, taskId]);

  useEffect(() => {
    if (!sessionPath) {
      return;
    }

    refreshFiles().catch((error: unknown) => {
      const userError = toUserFacingError(error, { message: "输出文件列表刷新失败。" });
      setLastError(userError.message);
      setLastErrorDetail(userError);
    });

    const timer = window.setInterval(() => {
      refreshFiles().catch((error: unknown) => {
        const userError = toUserFacingError(error, { message: "输出文件列表刷新失败。" });
        setLastError(userError.message);
        setLastErrorDetail(userError);
      });
    }, isRunning ? 2500 : 6000);

    return () => window.clearInterval(timer);
  }, [isRunning, refreshFiles, sessionPath]);

  const submitTask = useCallback(
    async (query: string, targetThreadId?: string) => {
      const cleanQuery = query.trim();
      if (!cleanQuery) {
        throw new Error("请输入研搜任务");
      }

      const nextThreadId = targetThreadId || threadId;

      setIsRunning(true);
      setIsCancelling(false);
      setEvents([]);
      setResult("");
      setLastError("");
      setLastErrorDetail(null);
      setTaskStatus("queued");
      try {
        const response = await startTask(cleanQuery, nextThreadId);
        applyTaskRecord(response);
        if (response.thread_id && response.thread_id !== threadId) {
          storeThreadId(response.thread_id);
          setThreadId(response.thread_id);
        }
        return response;
      } catch (error) {
        setIsRunning(false);
        setIsCancelling(false);
        throw error;
      }
    },
    [applyTaskRecord, threadId]
  );

  const cancelCurrentTask = useCallback(async () => {
    if (!isRunning || !taskId) {
      throw new Error("当前没有正在执行的任务");
    }

    setIsCancelling(true);
    setLastError("");
    setLastErrorDetail(null);
    try {
      const response = await cancelTask(taskId);
      applyTaskRecord(response);
      if (response.status === "cancelled") {
        setIsRunning(false);
        setIsCancelling(false);
        setResult((previous) => previous || "任务已取消");
      }
      return response;
    } catch (error) {
      setIsCancelling(false);
      throw error;
    }
  }, [applyTaskRecord, isRunning, taskId]);

  const uploadFiles = useCallback(
    async (items: UploadedItem[]) => {
      if (items.length === 0) {
        throw new Error("请选择要上传的文件");
      }

      const nextItems = items.filter((item) => !uploadedNameSetRef.current.has(item.name));

      if (nextItems.length === 0) {
        return {
          status: "uploaded",
          files: Array.from(uploadedNameSetRef.current)
        };
      }

      setIsUploading(true);
      setLastError("");
      setLastErrorDetail(null);
      try {
        const response = await uploadSessionFiles(
          nextItems.map((item) => item.raw),
          threadId
        );
        setUploadedItems((previous) => {
          const names = new Set(previous.map((item) => item.name));
          const next = [...previous];
          nextItems.forEach((item) => {
            if (!names.has(item.name)) {
              names.add(item.name);
              uploadedNameSetRef.current.add(item.name);
              next.push(item);
            }
          });
          return next;
        });
        return response;
      } finally {
        setIsUploading(false);
      }
    },
    [threadId]
  );

  const stats = useMemo(() => {
    const toolEvents = events.filter((event) => event.event === "tool_start").length;
    const assistantEvents = events.filter((event) => event.event === "assistant_call").length;
    const errorEvents = events.filter((event) => event.event === "error").length;

    return {
      toolEvents,
      assistantEvents,
      errorEvents,
      fileCount: files.length
    };
  }, [events, files.length]);

  return {
    connectionState,
    events,
    files,
    isCancelling,
    isRunning,
    isUploading,
    lastError,
    lastErrorDetail,
    lastPongAt,
    refreshFiles,
    resetSession,
    result,
    sessionPath,
    stats,
    cancelCurrentTask,
    submitTask,
    taskId,
    taskStatus,
    threadId,
    uploadFiles,
    uploadedItems
  };
}
