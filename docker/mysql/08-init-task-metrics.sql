-- M4-2：持久化任务 Token、成本、延迟、工具错误和阶段性能快照。

CREATE TABLE IF NOT EXISTS research_task_metrics (
    task_id CHAR(36) PRIMARY KEY,
    schema_version VARCHAR(16) NOT NULL,
    status VARCHAR(16) NOT NULL,
    provider VARCHAR(80) NOT NULL,
    model_name VARCHAR(200) NOT NULL,
    started_at DATETIME(6) NOT NULL,
    completed_at DATETIME(6) NOT NULL,
    queue_wait_seconds DECIMAL(16, 6) NOT NULL,
    duration_seconds DECIMAL(16, 6) NOT NULL,
    input_tokens BIGINT UNSIGNED NOT NULL,
    output_tokens BIGINT UNSIGNED NOT NULL,
    total_tokens BIGINT UNSIGNED NOT NULL,
    model_call_count INT UNSIGNED NOT NULL,
    estimated_cost_usd DECIMAL(20, 8) NULL,
    pricing_json JSON NOT NULL,
    tool_call_counts_json JSON NOT NULL,
    tool_error_counts_json JSON NOT NULL,
    assistant_call_counts_json JSON NOT NULL,
    operation_metrics_json JSON NOT NULL,
    recorded_at DATETIME(6) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    INDEX idx_task_metrics_completed (completed_at DESC),
    INDEX idx_task_metrics_status_completed (status, completed_at DESC),
    INDEX idx_task_metrics_model_completed (provider, model_name, completed_at DESC),
    CONSTRAINT fk_task_metrics_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_task_metrics_status CHECK (
        status IN ('succeeded', 'failed', 'cancelled', 'skipped')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
