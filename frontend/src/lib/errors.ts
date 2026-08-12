import type { UserFacingError } from "../types";

export const FALLBACK_ERROR: UserFacingError = {
  code: "CLIENT_REQUEST_FAILED",
  message: "请求未能完成。",
  suggestion: "请确认后端与依赖服务已启动，然后重新尝试。",
  retryable: true,
  category: "client"
};

export class ApiError extends Error {
  public readonly userError: UserFacingError;

  constructor(userError: UserFacingError) {
    super(userError.message);
    this.name = "ApiError";
    this.userError = userError;
  }
}

export function isUserFacingError(value: unknown): value is UserFacingError {
  if (!value || typeof value !== "object") {
    return false;
  }
  const candidate = value as Partial<UserFacingError>;
  return (
    typeof candidate.code === "string" &&
    typeof candidate.message === "string" &&
    typeof candidate.suggestion === "string" &&
    typeof candidate.retryable === "boolean" &&
    typeof candidate.category === "string"
  );
}

export function toUserFacingError(
  value: unknown,
  fallback: Partial<UserFacingError> = {}
): UserFacingError {
  if (value instanceof ApiError) {
    return value.userError;
  }
  if (isUserFacingError(value)) {
    return value;
  }
  return {
    ...FALLBACK_ERROR,
    ...fallback,
    message:
      value instanceof Error && value.message
        ? value.message
        : fallback.message || FALLBACK_ERROR.message
  };
}

export function taskError(task: {
  error_code?: string | null;
  error_message?: string | null;
  error_suggestion?: string | null;
  error_retryable?: boolean | null;
  error_category?: string | null;
}): UserFacingError {
  return {
    code: task.error_code || "TASK_EXECUTION_FAILED",
    message: task.error_message || "研究任务执行失败。",
    suggestion:
      task.error_suggestion || "可以重新执行；若问题持续出现，请记录 Task ID。",
    retryable: task.error_retryable ?? true,
    category: task.error_category || "internal"
  };
}
