"""M4-5 用户可见错误分类、脱敏与恢复建议。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|authorization|password|secret|token)\b\s*[:=]\s*[^\s,;]+"
)
_SECRET_TOKEN = re.compile(r"(?i)\b(?:sk|Bearer)[-_ ][A-Za-z0-9._-]{8,}\b")
_WINDOWS_PATH = re.compile(r"(?i)(?:[A-Z]:[\\/](?:[^\s<>:\"|?*]+[\\/])*[^\s<>:\"|?*]*)")
_POSIX_PATH = re.compile(
    r"(?i)(?<![A-Za-z0-9])/(?:home|users|tmp|var|workspace|mnt)/(?:[^\s/:]+/)*[^\s/:]*"
)
_TRACEBACK_LINE = re.compile(r"(?im)^\s*(?:Traceback \(most recent call last\):|File \".*)$")


@dataclass(frozen=True)
class PublicError:
    code: str
    message: str
    suggestion: str
    retryable: bool
    category: str

    def model_dump(self) -> dict[str, str | bool]:
        return {
            "code": self.code,
            "message": self.message,
            "suggestion": self.suggestion,
            "retryable": self.retryable,
            "category": self.category,
        }


_ERRORS = {
    "CONFIGURATION_REQUIRED": PublicError(
        code="CONFIGURATION_REQUIRED",
        message="模型服务尚未完成配置，当前无法启动研究任务。",
        suggestion="请检查本地 .env 中的 DeepSeek 配置，保存后重新启动后端。",
        retryable=False,
        category="configuration",
    ),
    "MODEL_AUTHENTICATION_FAILED": PublicError(
        code="MODEL_AUTHENTICATION_FAILED",
        message="模型服务认证失败，任务未能继续。",
        suggestion="请检查 DeepSeek API Key 是否正确、有效且有可用额度。",
        retryable=False,
        category="model",
    ),
    "MODEL_RATE_LIMITED": PublicError(
        code="MODEL_RATE_LIMITED",
        message="模型服务当前请求较多或额度受限。",
        suggestion="请稍后重新执行；若持续出现，请检查账户额度与并发限制。",
        retryable=True,
        category="model",
    ),
    "MODEL_TIMEOUT": PublicError(
        code="MODEL_TIMEOUT",
        message="模型服务响应超时，任务未在预期时间内完成。",
        suggestion="可以直接重新执行；复杂任务也可缩小研究范围后再试。",
        retryable=True,
        category="model",
    ),
    "EXTERNAL_SERVICE_UNAVAILABLE": PublicError(
        code="EXTERNAL_SERVICE_UNAVAILABLE",
        message="任务依赖的外部服务暂时不可用。",
        suggestion="请确认网络、DeepSeek、Tavily 或 RAGFlow 状态后重新执行。",
        retryable=True,
        category="integration",
    ),
    "DATABASE_UNAVAILABLE": PublicError(
        code="DATABASE_UNAVAILABLE",
        message="任务数据库暂时不可用。",
        suggestion="请确认 Docker Desktop 和 MySQL 容器已启动，再重新执行。",
        retryable=True,
        category="database",
    ),
    "SQL_REJECTED": PublicError(
        code="SQL_REJECTED",
        message="数据库查询未通过只读安全规则。",
        suggestion="请调整问题，明确只查询允许的业务表和字段后重新执行。",
        retryable=True,
        category="database",
    ),
    "FILE_PROCESSING_FAILED": PublicError(
        code="FILE_PROCESSING_FAILED",
        message="上传文件或报告产物处理失败。",
        suggestion="请检查文件格式与内容是否完整，必要时重新上传后再试。",
        retryable=True,
        category="file",
    ),
    "QUALITY_GATE_FAILED": PublicError(
        code="QUALITY_GATE_FAILED",
        message="报告未通过证据或引用质量校验。",
        suggestion="请补充更可靠的数据来源，或缩小问题范围后重新执行。",
        retryable=True,
        category="quality",
    ),
    "TASK_EXECUTION_FAILED": PublicError(
        code="TASK_EXECUTION_FAILED",
        message="研究任务执行失败，但已安全保存现有进度和产物。",
        suggestion="可以重新执行；若问题持续出现，请记录 Task ID 并查看后端日志。",
        retryable=True,
        category="internal",
    ),
    "SERVICE_UNAVAILABLE": PublicError(
        code="SERVICE_UNAVAILABLE",
        message="服务暂时不可用。",
        suggestion="请确认后端和依赖服务已启动，稍后重试。",
        retryable=True,
        category="service",
    ),
    "INVALID_REQUEST": PublicError(
        code="INVALID_REQUEST",
        message="请求内容不符合要求。",
        suggestion="请检查输入内容后重新提交。",
        retryable=False,
        category="request",
    ),
    "RESOURCE_NOT_FOUND": PublicError(
        code="RESOURCE_NOT_FOUND",
        message="请求的任务或资源不存在。",
        suggestion="请刷新任务历史后重新选择。",
        retryable=False,
        category="request",
    ),
    "ACCESS_DENIED": PublicError(
        code="ACCESS_DENIED",
        message="当前请求没有访问该资源的权限。",
        suggestion="请返回任务历史并选择当前任务生成的文件。",
        retryable=False,
        category="request",
    ),
}


def redact_sensitive_text(value: Any, *, limit: int = 1_000) -> str:
    """移除密钥、绝对路径和 traceback 行，供事件与内部审计摘要复用。"""

    text = str(value or "")
    text = _SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    text = _SECRET_TOKEN.sub("[REDACTED]", text)
    text = _WINDOWS_PATH.sub("[LOCAL_PATH]", text)
    text = _POSIX_PATH.sub("[LOCAL_PATH]", text)
    text = _TRACEBACK_LINE.sub("[INTERNAL_TRACE]", text)
    return text[:limit]


def classify_exception(error: BaseException) -> PublicError:
    """把任意内部异常映射为稳定、无实现细节的用户错误。"""

    type_name = type(error).__name__.casefold()
    text = f"{type(error).__name__}: {redact_sensitive_text(error)}".casefold()

    if "llmconfiguration" in type_name or any(
        marker in text for marker in ("deepseek_api_key", "base_url 必须", "未配置")
    ):
        return _ERRORS["CONFIGURATION_REQUIRED"]
    if any(marker in text for marker in ("authentication", "unauthorized", "invalid api key", "401", "403")):
        return _ERRORS["MODEL_AUTHENTICATION_FAILED"]
    if any(marker in text for marker in ("ratelimit", "rate limit", "too many requests", "429", "额度")):
        return _ERRORS["MODEL_RATE_LIMITED"]
    if "timeout" in type_name or any(marker in text for marker in ("timed out", "超时")):
        return _ERRORS["MODEL_TIMEOUT"]
    if any(marker in text for marker in ("sqlsecurity", "sql 安全", "只读", "禁止访问表")):
        return _ERRORS["SQL_REJECTED"]
    if any(marker in text for marker in ("mysql", "database", "connection refused", "can't connect", "数据库")):
        return _ERRORS["DATABASE_UNAVAILABLE"]
    if any(marker in text for marker in ("citation", "引用报告", "质量校验", "quality gate")):
        return _ERRORS["QUALITY_GATE_FAILED"]
    if any(marker in text for marker in ("file", "pdf", "markdown", "文档", "文件")):
        return _ERRORS["FILE_PROCESSING_FAILED"]
    if any(
        marker in text
        for marker in (
            "connection",
            "network",
            "service unavailable",
            "temporarily unavailable",
            "模型服务暂时不可用",
            "tavily",
            "ragflow",
            "deepseek",
        )
    ):
        return _ERRORS["EXTERNAL_SERVICE_UNAVAILABLE"]
    return _ERRORS["TASK_EXECUTION_FAILED"]


def classify_stored_error(code: str | None, message: str | None) -> PublicError:
    """兼容历史任务：旧记录的原始异常也必须重新分类后才返回前端。"""

    if code in _ERRORS:
        return _ERRORS[code]
    proxy = RuntimeError(f"{code or ''}: {message or ''}")
    return classify_exception(proxy)


def public_http_error(status_code: int, detail: object) -> PublicError:
    if status_code == 404:
        return _ERRORS["RESOURCE_NOT_FOUND"]
    if status_code in {400, 409, 422}:
        return _ERRORS["INVALID_REQUEST"]
    if status_code in {401, 403}:
        return _ERRORS["ACCESS_DENIED"]
    if status_code >= 500:
        classified = classify_exception(RuntimeError(str(detail)))
        return classified if classified.code != "TASK_EXECUTION_FAILED" else _ERRORS["SERVICE_UNAVAILABLE"]
    return _ERRORS["TASK_EXECUTION_FAILED"]


def get_public_error(code: str) -> PublicError:
    """按稳定错误码返回模板；未知错误统一降级为内部任务失败。"""

    return _ERRORS.get(code, _ERRORS["TASK_EXECUTION_FAILED"])


def sanitize_event_data(value: Any, *, key: str = "") -> Any:
    """递归清理监控事件，避免工具参数泄露 secret 与本机路径。"""

    normalized_key = key.casefold()
    if any(marker in normalized_key for marker in ("key", "secret", "password", "authorization", "token")):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(item_key): sanitize_event_data(item, key=str(item_key)) for item_key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_event_data(item, key=key) for item in value[:50]]
    if isinstance(value, str):
        return redact_sensitive_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_sensitive_text(value)
