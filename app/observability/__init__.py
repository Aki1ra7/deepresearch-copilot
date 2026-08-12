"""M4-1 OpenTelemetry 全链路追踪公共接口。"""

from app.observability.models import (
    TaskTraceReport,
    TaskTraceStatus,
    TraceSpanRecord,
    TraceTreeNode,
    build_task_trace_report,
)
from app.observability.performance import (
    OperationPerformance,
    PerformanceSummary,
    TaskPerformanceRecord,
    build_task_performance,
    summarize_performance,
    write_task_performance,
)
from app.observability.performance_repository import (
    CREATE_TASK_METRICS_TABLE_SQL,
    InMemoryPerformanceRepository,
    MySQLPerformanceRepository,
    PerformanceRepositoryError,
)
from app.observability.prometheus import PrometheusMetrics, prometheus_metrics
from app.observability.repository import (
    CREATE_TRACE_SPANS_TABLE_SQL,
    InMemoryTraceRepository,
    MySQLTraceRepository,
    TraceRepositoryError,
)
from app.observability.tracing import (
    AgentTraceCallbackHandler,
    configure_trace_exporter,
    current_trace_context,
    task_trace,
    traced_database,
    traced_operation,
    traced_tool,
)

__all__ = [
    "AgentTraceCallbackHandler",
    "CREATE_TRACE_SPANS_TABLE_SQL",
    "CREATE_TASK_METRICS_TABLE_SQL",
    "InMemoryTraceRepository",
    "InMemoryPerformanceRepository",
    "MySQLTraceRepository",
    "MySQLPerformanceRepository",
    "OperationPerformance",
    "PerformanceRepositoryError",
    "PerformanceSummary",
    "PrometheusMetrics",
    "TaskTraceReport",
    "TaskTraceStatus",
    "TaskPerformanceRecord",
    "TraceRepositoryError",
    "TraceSpanRecord",
    "TraceTreeNode",
    "build_task_trace_report",
    "build_task_performance",
    "configure_trace_exporter",
    "current_trace_context",
    "prometheus_metrics",
    "summarize_performance",
    "task_trace",
    "traced_database",
    "traced_operation",
    "traced_tool",
    "write_task_performance",
]
