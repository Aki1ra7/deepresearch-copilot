-- M2-1：结构化证据、结论以及二者之间的可审计引用关系。

CREATE TABLE IF NOT EXISTS research_evidence (
    evidence_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    source_type VARCHAR(24) NOT NULL,
    data_origin VARCHAR(24) NOT NULL,
    title VARCHAR(500) NOT NULL,
    excerpt TEXT NOT NULL,
    source_name VARCHAR(255) NULL,
    source_url VARCHAR(2048) NULL,
    source_locator VARCHAR(700) NULL,
    source_query TEXT NULL,
    published_at DATETIME(6) NULL,
    retrieved_at DATETIME(6) NOT NULL,
    credibility_score DECIMAL(4,3) NOT NULL DEFAULT 0.500,
    metadata_json JSON NOT NULL,
    content_hash CHAR(64) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_research_evidence_id_task (evidence_id, task_id),
    INDEX idx_research_evidence_task_retrieved (task_id, retrieved_at DESC),
    INDEX idx_research_evidence_task_source (task_id, source_type),
    INDEX idx_research_evidence_task_hash (task_id, content_hash),
    CONSTRAINT fk_research_evidence_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_research_evidence_source CHECK (
        source_type IN ('web', 'database', 'knowledge_base', 'uploaded_file')
    ),
    CONSTRAINT chk_research_evidence_origin CHECK (
        data_origin IN ('public', 'internal', 'user_provided', 'synthetic')
    ),
    CONSTRAINT chk_research_evidence_score CHECK (
        credibility_score >= 0 AND credibility_score <= 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS research_claims (
    claim_id CHAR(36) NOT NULL PRIMARY KEY,
    task_id CHAR(36) NOT NULL,
    claim_type VARCHAR(24) NOT NULL,
    claim_text TEXT NOT NULL,
    claim_status VARCHAR(32) NOT NULL DEFAULT 'draft',
    confidence_score DECIMAL(4,3) NOT NULL DEFAULT 0.500,
    reasoning TEXT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_research_claim_id_task (claim_id, task_id),
    INDEX idx_research_claim_task_created (task_id, created_at),
    INDEX idx_research_claim_task_type (task_id, claim_type),
    CONSTRAINT fk_research_claim_task
        FOREIGN KEY (task_id) REFERENCES research_tasks(task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_research_claim_type CHECK (
        claim_type IN ('fact', 'inference', 'recommendation')
    ),
    CONSTRAINT chk_research_claim_status CHECK (
        claim_status IN ('draft', 'supported', 'disputed', 'insufficient_evidence')
    ),
    CONSTRAINT chk_research_claim_score CHECK (
        confidence_score >= 0 AND confidence_score <= 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS claim_evidence_links (
    claim_id CHAR(36) NOT NULL,
    evidence_id CHAR(36) NOT NULL,
    task_id CHAR(36) NOT NULL,
    relationship VARCHAR(16) NOT NULL DEFAULT 'supports',
    relevance_score DECIMAL(4,3) NOT NULL DEFAULT 1.000,
    notes TEXT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (claim_id, evidence_id),
    INDEX idx_claim_evidence_evidence (evidence_id, claim_id),
    INDEX idx_claim_evidence_task (task_id),
    CONSTRAINT fk_claim_evidence_claim
        FOREIGN KEY (claim_id, task_id)
        REFERENCES research_claims(claim_id, task_id)
        ON DELETE CASCADE,
    CONSTRAINT fk_claim_evidence_evidence
        FOREIGN KEY (evidence_id, task_id)
        REFERENCES research_evidence(evidence_id, task_id)
        ON DELETE CASCADE,
    CONSTRAINT chk_claim_evidence_relationship CHECK (
        relationship IN ('supports', 'contradicts', 'context')
    ),
    CONSTRAINT chk_claim_evidence_score CHECK (
        relevance_score >= 0 AND relevance_score <= 1
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
