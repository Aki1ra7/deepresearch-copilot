-- M4-1：保存 OpenTelemetry Span，支持按 task_id 查询完整调用树和步骤耗时。

CREATE TABLE IF NOT EXISTS research_trace_spans (
    span_id CHAR(16) PRIMARY KEY,
    trace_id CHAR(32) NOT NULL,
    parent_span_id CHAR(16) NULL,
    task_id CHAR(36) NOT NULL,
    thread_id VARCHAR(64) NULL,
    span_name VARCHAR(255) NOT NULL,
    span_kind VARCHAR(32) NOT NULL,
    status_code VARCHAR(16) NOT NULL,
    status_message VARCHAR(1000) NULL,
    started_at DATETIME(6) NOT NULL,
    ended_at DATETIME(6) NOT NULL,
    duration_ms DECIMAL(16, 3) NOT NULL,
    attributes_json JSON NOT NULL,
    events_json JSON NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    INDEX idx_trace_spans_task_started (task_id, started_at, span_id),
    INDEX idx_trace_spans_trace_started (trace_id, started_at, span_id),
    INDEX idx_trace_spans_task_status (task_id, status_code),
    CONSTRAINT fk_trace_spans_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_trace_span_status CHECK (
        status_code IN ('unset', 'ok', 'error')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
