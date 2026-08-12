import {
  ArrowRightOutlined,
  DatabaseOutlined,
  FileSearchOutlined,
  GlobalOutlined,
  LinkOutlined,
  SafetyCertificateOutlined
} from "@ant-design/icons";
import { Button, Empty, Segmented, Select, Spin, Tag } from "antd";
import { useEffect, useMemo, useState } from "react";
import { getCitationReport, getTaskClaims, getTaskEvidence } from "../lib/api";
import type {
  CitationManifestItem,
  CitationReportManifest,
  ClaimRecord,
  ClaimStatus,
  ClaimType,
  DataOrigin,
  EvidenceRecord,
  EvidenceSourceType,
  TaskStatus
} from "../types";

const SOURCE_META: Record<EvidenceSourceType, { label: string; color: string }> = {
  web: { label: "公开网页", color: "cyan" },
  database: { label: "数据库", color: "blue" },
  knowledge_base: { label: "知识库", color: "purple" },
  uploaded_file: { label: "上传文件", color: "gold" }
};

const ORIGIN_LABELS: Record<DataOrigin, string> = {
  public: "公开数据",
  internal: "内部数据",
  user_provided: "用户提供",
  synthetic: "仿真数据"
};

const CLAIM_META: Record<ClaimType, { label: string; color: string }> = {
  fact: { label: "事实", color: "green" },
  inference: { label: "推断", color: "cyan" },
  recommendation: { label: "建议", color: "purple" }
};

const CLAIM_STATUS_META: Record<ClaimStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  supported: { label: "有证据", color: "green" },
  disputed: { label: "存在争议", color: "red" },
  insufficient_evidence: { label: "证据不足", color: "gold" }
};

const RELATIONSHIP_META = {
  supports: { label: "支持", color: "green" },
  contradicts: { label: "反驳", color: "red" },
  context: { label: "背景", color: "blue" }
} as const;

type ClaimFilter = "all" | ClaimType;

interface EvidencePanelProps {
  taskId: string;
  taskStatus: TaskStatus;
}

interface CitationLookup {
  canonicalEvidenceId: string;
  item: CitationManifestItem;
}

function formatDate(value?: string | null): string {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "--";
  }
  return date.toLocaleString("zh-CN", {
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit"
  });
}

function SourceIcon({ sourceType }: { sourceType: EvidenceSourceType }) {
  if (sourceType === "web") {
    return <GlobalOutlined aria-hidden />;
  }
  if (sourceType === "database") {
    return <DatabaseOutlined aria-hidden />;
  }
  return <FileSearchOutlined aria-hidden />;
}

export function EvidencePanel({ taskId, taskStatus }: EvidencePanelProps) {
  const [evidence, setEvidence] = useState<EvidenceRecord[]>([]);
  const [claims, setClaims] = useState<ClaimRecord[]>([]);
  const [manifest, setManifest] = useState<CitationReportManifest | null>(null);
  const [selectedClaimId, setSelectedClaimId] = useState("");
  const [selectedEvidenceId, setSelectedEvidenceId] = useState("");
  const [claimFilter, setClaimFilter] = useState<ClaimFilter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let disposed = false;
    setLoading(true);
    setError("");
    setEvidence([]);
    setClaims([]);
    setManifest(null);

    Promise.allSettled([
      getTaskEvidence(taskId),
      getTaskClaims(taskId),
      getCitationReport(taskId)
    ])
      .then(([evidenceResult, claimsResult, manifestResult]) => {
        if (disposed) {
          return;
        }
        const nextEvidence =
          evidenceResult.status === "fulfilled" ? evidenceResult.value.evidence : [];
        const nextClaims = claimsResult.status === "fulfilled" ? claimsResult.value.claims : [];
        const nextManifest =
          manifestResult.status === "fulfilled" ? manifestResult.value : null;

        setEvidence(nextEvidence);
        setClaims(nextClaims);
        setManifest(nextManifest);
        setSelectedClaimId(nextClaims[0]?.claim_id || "");

        const canonicalByEvidence = new Map<string, string>();
        nextManifest?.citations.forEach((item) => {
          canonicalByEvidence.set(item.evidence_id, item.evidence_id);
          item.duplicate_evidence_ids.forEach((id) => {
            canonicalByEvidence.set(id, item.evidence_id);
          });
        });
        const firstClaimEvidenceId = nextClaims[0]?.citations[0]?.evidence_id;
        setSelectedEvidenceId(
          (firstClaimEvidenceId && canonicalByEvidence.get(firstClaimEvidenceId)) ||
            firstClaimEvidenceId ||
            nextManifest?.citations[0]?.evidence_id ||
            nextEvidence[0]?.evidence_id ||
            ""
        );

        if (evidenceResult.status === "rejected" && claimsResult.status === "rejected") {
          setError("证据与结论数据暂时不可用");
        }
      })
      .finally(() => {
        if (!disposed) {
          setLoading(false);
        }
      });

    return () => {
      disposed = true;
    };
  }, [taskId, taskStatus]);

  const evidenceById = useMemo(
    () => new Map(evidence.map((item) => [item.evidence_id, item])),
    [evidence]
  );

  const citationByEvidence = useMemo(() => {
    const lookup = new Map<string, CitationLookup>();
    manifest?.citations.forEach((item) => {
      const value = { canonicalEvidenceId: item.evidence_id, item };
      lookup.set(item.evidence_id, value);
      item.duplicate_evidence_ids.forEach((id) => lookup.set(id, value));
    });
    return lookup;
  }, [manifest]);

  const orderedEvidence = useMemo(() => {
    const result: EvidenceRecord[] = [];
    const seen = new Set<string>();
    manifest?.citations.forEach((citation) => {
      const item = evidenceById.get(citation.evidence_id);
      if (item && !seen.has(item.evidence_id)) {
        seen.add(item.evidence_id);
        result.push(item);
      }
    });
    evidence.forEach((item) => {
      const canonicalId = citationByEvidence.get(item.evidence_id)?.canonicalEvidenceId;
      if (canonicalId && canonicalId !== item.evidence_id) {
        return;
      }
      if (!seen.has(item.evidence_id)) {
        seen.add(item.evidence_id);
        result.push(item);
      }
    });
    return result;
  }, [citationByEvidence, evidence, evidenceById, manifest]);

  const visibleClaims = useMemo(
    () => claims.filter((claim) => claimFilter === "all" || claim.claim_type === claimFilter),
    [claimFilter, claims]
  );

  useEffect(() => {
    if (visibleClaims.some((claim) => claim.claim_id === selectedClaimId)) {
      return;
    }
    setSelectedClaimId(visibleClaims[0]?.claim_id || "");
  }, [selectedClaimId, visibleClaims]);

  const selectedEvidence = evidenceById.get(selectedEvidenceId) || orderedEvidence[0] || null;
  const selectedCitation = selectedEvidence
    ? citationByEvidence.get(selectedEvidence.evidence_id)?.item || null
    : null;

  const relatedClaims = useMemo(() => {
    if (!selectedEvidence) {
      return [];
    }
    return claims.flatMap((claim) => {
      const citations = claim.citations.filter((citation) => {
        const canonicalId =
          citationByEvidence.get(citation.evidence_id)?.canonicalEvidenceId || citation.evidence_id;
        return canonicalId === selectedEvidence.evidence_id;
      });
      return citations.map((citation) => ({ claim, citation }));
    });
  }, [citationByEvidence, claims, selectedEvidence]);

  function selectEvidence(evidenceId: string) {
    const canonicalId = citationByEvidence.get(evidenceId)?.canonicalEvidenceId || evidenceId;
    if (!evidenceById.has(canonicalId)) {
      return;
    }
    setSelectedEvidenceId(canonicalId);
    window.requestAnimationFrame(() => {
      document.getElementById("evidence-detail-card")?.scrollIntoView({
        behavior: "smooth",
        block: "nearest"
      });
    });
  }

  function selectClaim(claim: ClaimRecord, jumpToEvidence = false) {
    setSelectedClaimId(claim.claim_id);
    if (jumpToEvidence && claim.citations[0]) {
      selectEvidence(claim.citations[0].evidence_id);
    }
    window.requestAnimationFrame(() => {
      document.getElementById(`claim-${claim.claim_id}`)?.scrollIntoView({
        behavior: "smooth",
        block: "nearest"
      });
    });
  }

  if (loading) {
    return (
      <section className="history-section evidence-chain-section">
        <div className="evidence-loading">
          <Spin />
          <span>正在构建结论与证据关系</span>
        </div>
      </section>
    );
  }

  return (
    <section className="history-section evidence-chain-section">
      <div className="history-section-heading evidence-heading">
        <div>
          <span>EVIDENCE CHAIN</span>
          <h3>结论与证据面板</h3>
          <p>点击结论后的引用编号查看原始证据；证据详情可反向定位关联结论。</p>
        </div>
        <Tag color={manifest?.validation.valid ? "green" : manifest ? "red" : "default"}>
          {manifest
            ? `引用校验${manifest.validation.valid ? "通过" : "未通过"}`
            : "引用报告待生成"}
        </Tag>
      </div>

      {error ? <p className="history-error evidence-error">{error}</p> : null}

      <div className="evidence-summary-grid" aria-label="证据链摘要">
        <article><span>结构化结论</span><strong>{claims.length}</strong></article>
        <article><span>原始证据</span><strong>{evidence.length}</strong></article>
        <article>
          <span>去重后引用</span>
          <strong>{manifest?.summary.cited_evidence_count ?? "--"}</strong>
        </article>
        <article>
          <span>引用覆盖率</span>
          <strong>
            {manifest ? `${(manifest.validation.citation_coverage * 100).toFixed(0)}%` : "--"}
          </strong>
        </article>
      </div>

      {claims.length === 0 && evidence.length === 0 ? (
        <div className="evidence-empty">
          <Empty
            description={
              taskStatus === "queued" || taskStatus === "running"
                ? "研究完成后将在这里生成证据链"
                : "该任务没有可展示的结构化证据"
            }
            image={Empty.PRESENTED_IMAGE_SIMPLE}
          />
        </div>
      ) : (
        <div className="evidence-chain-grid">
          <div className="claim-browser">
            <div className="evidence-subheading">
              <div>
                <span>CLAIMS</span>
                <strong>报告结论</strong>
              </div>
              <span>{visibleClaims.length} 条</span>
            </div>
            <Segmented
              block
              onChange={(value) => setClaimFilter(value as ClaimFilter)}
              options={[
                { label: "全部", value: "all" },
                { label: "事实", value: "fact" },
                { label: "推断", value: "inference" },
                { label: "建议", value: "recommendation" }
              ]}
              size="small"
              value={claimFilter}
            />
            <div className="claim-list">
              {visibleClaims.map((claim) => {
                const typeMeta = CLAIM_META[claim.claim_type];
                const statusMeta = CLAIM_STATUS_META[claim.status];
                return (
                  <article
                    className={`claim-card${selectedClaimId === claim.claim_id ? " claim-card--active" : ""}`}
                    id={`claim-${claim.claim_id}`}
                    key={claim.claim_id}
                  >
                    <button className="claim-card-main" onClick={() => selectClaim(claim)} type="button">
                      <span className="claim-card-tags">
                        <Tag color={typeMeta.color}>{typeMeta.label}</Tag>
                        <Tag color={statusMeta.color}>{statusMeta.label}</Tag>
                        <em>置信度 {(claim.confidence_score * 100).toFixed(0)}%</em>
                      </span>
                      <strong>{claim.text}</strong>
                    </button>
                    <div className="claim-citation-row">
                      {claim.citations.length ? (
                        claim.citations.map((citation, index) => {
                          const citationMeta = citationByEvidence.get(citation.evidence_id)?.item;
                          const relation = RELATIONSHIP_META[citation.relationship];
                          return (
                            <button
                              key={`${claim.claim_id}-${citation.evidence_id}`}
                              onClick={() => selectEvidence(citation.evidence_id)}
                              title={`${relation.label}证据，相关性 ${(citation.relevance_score * 100).toFixed(0)}%`}
                              type="button"
                            >
                              {citationMeta ? `[${citationMeta.number}]` : `证据 ${index + 1}`}
                            </button>
                          );
                        })
                      ) : (
                        <span>未关联证据</span>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          </div>

          <div className="evidence-browser" id="evidence-detail-card">
            <div className="evidence-subheading evidence-detail-selector">
              <div>
                <span>EVIDENCE</span>
                <strong>原始证据</strong>
              </div>
              <Select
                aria-label="选择原始证据"
                onChange={setSelectedEvidenceId}
                options={orderedEvidence.map((item) => {
                  const citation = citationByEvidence.get(item.evidence_id)?.item;
                  return {
                    label: `${citation ? `[${citation.number}] ` : ""}${item.title}`,
                    value: item.evidence_id
                  };
                })}
                placeholder="选择证据"
                showSearch
                value={selectedEvidence?.evidence_id}
              />
            </div>

            {selectedEvidence ? (
              <article className="evidence-detail-card">
                <header>
                  <div className="evidence-source-icon">
                    <SourceIcon sourceType={selectedEvidence.source_type} />
                  </div>
                  <div>
                    <div className="evidence-tags">
                      {selectedCitation ? <Tag color="cyan">引用 [{selectedCitation.number}]</Tag> : null}
                      <Tag color={SOURCE_META[selectedEvidence.source_type].color}>
                        {SOURCE_META[selectedEvidence.source_type].label}
                      </Tag>
                      <Tag>{ORIGIN_LABELS[selectedEvidence.data_origin]}</Tag>
                    </div>
                    <h4>{selectedEvidence.title}</h4>
                    <span>{selectedEvidence.source_name || "未标注来源名称"}</span>
                  </div>
                </header>

                <div className="evidence-score-grid">
                  <div>
                    <SafetyCertificateOutlined />
                    <span>采集可信度</span>
                    <strong>{(selectedEvidence.credibility_score * 100).toFixed(0)}%</strong>
                  </div>
                  <div>
                    <LinkOutlined />
                    <span>引用质量分</span>
                    <strong>
                      {selectedCitation ? `${(selectedCitation.quality_score * 100).toFixed(0)}%` : "--"}
                    </strong>
                  </div>
                </div>

                <dl className="evidence-metadata">
                  <div><dt>抓取时间</dt><dd>{formatDate(selectedEvidence.retrieved_at)}</dd></div>
                  <div><dt>发布日期</dt><dd>{formatDate(selectedEvidence.published_at)}</dd></div>
                  {selectedEvidence.source_locator ? (
                    <div><dt>来源定位</dt><dd><code>{selectedEvidence.source_locator}</code></dd></div>
                  ) : null}
                </dl>

                {selectedEvidence.source_url ? (
                  <Button
                    className="evidence-source-link"
                    href={selectedEvidence.source_url}
                    icon={<GlobalOutlined />}
                    rel="noreferrer"
                    target="_blank"
                  >
                    打开原始来源
                  </Button>
                ) : null}

                <div className="evidence-excerpt">
                  <span>证据摘录</span>
                  <blockquote>{selectedEvidence.excerpt}</blockquote>
                </div>

                {selectedEvidence.source_query ? (
                  <details className="evidence-query">
                    <summary>查看实际执行 SQL</summary>
                    <pre><code>{selectedEvidence.source_query}</code></pre>
                  </details>
                ) : null}

                {selectedCitation?.duplicate_evidence_ids.length ? (
                  <p className="evidence-dedup-note">
                    已合并 {selectedCitation.duplicate_evidence_ids.length} 条重复证据，引用统一指向当前来源。
                  </p>
                ) : null}

                <div className="evidence-related-claims">
                  <span>关联结论 · {relatedClaims.length}</span>
                  {relatedClaims.length ? (
                    <ul>
                      {relatedClaims.map(({ claim, citation }) => {
                        const relation = RELATIONSHIP_META[citation.relationship];
                        return (
                          <li key={`${claim.claim_id}-${citation.evidence_id}`}>
                            <Tag color={relation.color}>{relation.label}</Tag>
                            <button onClick={() => selectClaim(claim)} type="button">
                              <span>{claim.text}</span>
                              <ArrowRightOutlined />
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <p>当前证据尚未关联结构化结论。</p>
                  )}
                </div>
              </article>
            ) : (
              <Empty description="选择一条证据查看详情" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            )}
          </div>
        </div>
      )}
    </section>
  );
}
