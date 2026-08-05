-- M1-1：持久化研究任务、状态、失败原因与生成产物。

CREATE TABLE IF NOT EXISTS research_tasks (
    task_id CHAR(36) PRIMARY KEY,
    thread_id VARCHAR(64) NOT NULL,
    query_text TEXT NOT NULL,
    status VARCHAR(16) NOT NULL,
    output_dir VARCHAR(512) NULL,
    result_text LONGTEXT NULL,
    error_code VARCHAR(64) NULL,
    error_message TEXT NULL,
    cancellation_requested_at DATETIME(6) NULL,
    queued_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    started_at DATETIME(6) NULL,
    completed_at DATETIME(6) NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    INDEX idx_research_tasks_thread_created (thread_id, created_at DESC),
    INDEX idx_research_tasks_status_updated (status, updated_at DESC),
    CONSTRAINT chk_research_tasks_status CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_artifacts (
    artifact_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    relative_path VARCHAR(700) NOT NULL,
    name VARCHAR(255) NOT NULL,
    media_type VARCHAR(128) NULL,
    size_bytes BIGINT UNSIGNED NOT NULL,
    modified_at DATETIME(6) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_task_artifact_path (task_id, relative_path),
    INDEX idx_task_artifacts_task_created (task_id, created_at DESC),
    CONSTRAINT fk_task_artifacts_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
