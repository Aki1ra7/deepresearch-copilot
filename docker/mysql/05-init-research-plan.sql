-- M2-3：任务执行前的结构化研究计划及生成重试信息。

CREATE TABLE IF NOT EXISTS research_plans (
    plan_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    plan_version INT UNSIGNED NOT NULL,
    objective TEXT NOT NULL,
    plan_json JSON NOT NULL,
    generation_attempts TINYINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_research_plan_task_version (task_id, plan_version),
    INDEX idx_research_plan_task_created (task_id, created_at DESC),
    CONSTRAINT fk_research_plan_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_research_plan_attempts CHECK (
        generation_attempts >= 1 AND generation_attempts <= 3
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

