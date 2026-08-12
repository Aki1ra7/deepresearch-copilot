-- M2-5：可版本化的机器可读研究质量报告。

CREATE TABLE IF NOT EXISTS research_quality_reports (
    report_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    report_version INT UNSIGNED NOT NULL,
    quality_score DECIMAL(5,2) NOT NULL,
    quality_grade CHAR(1) NOT NULL,
    passed BOOLEAN NOT NULL,
    report_json JSON NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_quality_report_task_version (task_id, report_version),
    INDEX idx_quality_report_task_created (task_id, created_at DESC),
    CONSTRAINT fk_quality_report_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_quality_report_score CHECK (
        quality_score >= 0 AND quality_score <= 100
    ),
    CONSTRAINT chk_quality_report_grade CHECK (
        quality_grade IN ('A', 'B', 'C', 'D')
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
