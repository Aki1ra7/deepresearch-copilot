import {
  BranchesOutlined,
  ClockCircleOutlined,
  CloseCircleOutlined,
  DownloadOutlined,
  FileTextOutlined,
  HistoryOutlined,
  ReloadOutlined,
  RetweetOutlined,
  SearchOutlined,
  StopOutlined,
  ThunderboltOutlined
} from "@ant-design/icons";
import {
  Button,
  Drawer,
  Empty,
  Input,
  Popconfirm,
  Segmented,
  Select,
  Spin,
  Tag,
  Tooltip
} from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  getDownloadUrl,
  getTask,
  getTaskPerformance,
  getTaskTrace,
  listTasks
} from "../lib/api";
import type {
  TaskPerformance,
  TaskRecord,
  TaskStatus,
  TaskTraceSummary
} from "../types";
import { taskError } from "../lib/errors";
import { EvidencePanel } from "./EvidencePanel";
import { FailureNotice } from "./FailureNotice";
import { MarkdownRenderer } from "./MarkdownRenderer";

const ACTIVE_STATUSES: TaskStatus[] = ["queued", "running"];

const STATUS_META: Record<TaskStatus, { label: string; color: string }> = {
  queued: { label: "排队中", color: "gold" },
  running: { label: "执行中", color: "cyan" },
  succeeded: { label: "已完成", color: "green" },
  failed: { label: "失败", color: "red" },
  cancelled: { label: "已取消", color: "default" }
};

type HistoryScope = "all" | "current";
type StatusFilter = "all" | TaskStatus;

interface TaskHistoryDrawerProps {
  currentTaskId: string;
  currentThreadId: string;
  open: boolean;
  onCancel: (task: TaskRecord) => Promise<void>;
  onClose: () => void;
  onRetry: (task: TaskRecord) => Promise<void>;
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
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
}

function formatDuration(task: TaskRecord): string {
  const start = new Date(task.started_at || task.queued_at).getTime();
  const end = new Date(task.completed_at || task.updated_at).getTime();
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) {
    return "--";
  }
  const seconds = (end - start) / 1000;
  if (seconds < 60) {
    return `${seconds.toFixed(1)} 秒`;
  }
  return `${Math.floor(seconds / 60)} 分 ${Math.round(seconds % 60)} 秒`;
}

function formatBytes(value: number): string {
  if (value < 1024) {
    return `${value} B`;
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KB`;
  }
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function shortId(value: string): string {
  return value.slice(0, 8);
}

export function TaskHistoryDrawer({
  currentTaskId,
  currentThreadId,
  open,
  onCancel,
  onClose,
  onRetry
}: TaskHistoryDrawerProps) {
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [scope, setScope] = useState<HistoryScope>("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [search, setSearch] = useState("");
  const [selectedTaskId, setSelectedTaskId] = useState("");
  const [detail, setDetail] = useState<TaskRecord | null>(null);
  const [performance, setPerformance] = useState<TaskPerformance | null>(null);
  const [trace, setTrace] = useState<TaskTraceSummary | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionTaskId, setActionTaskId] = useState("");
  const [listError, setListError] = useState("");
  const [detailError, setDetailError] = useState("");
  const selectedTaskUpdatedAt = tasks.find(
    (task) => task.task_id === selectedTaskId
  )?.updated_at;

  const refresh = useCallback(async () => {
    setListLoading(true);
    setListError("");
    try {
      const response = await listTasks(
        scope === "current" ? currentThreadId : undefined,
        100
      );
      setTasks(response.tasks);
      setSelectedTaskId((previous) => {
        if (previous && response.tasks.some((task) => task.task_id === previous)) {
          return previous;
        }
        const current = response.tasks.find((task) => task.task_id === currentTaskId);
        return current?.task_id || response.tasks[0]?.task_id || "";
      });
    } catch (error) {
      setListError(error instanceof Error ? error.message : "任务历史加载失败");
    } finally {
      setListLoading(false);
    }
  }, [currentTaskId, currentThreadId, scope]);

  useEffect(() => {
    if (open) {
      void refresh();
    }
  }, [open, refresh]);

  useEffect(() => {
    if (!open || !tasks.some((task) => ACTIVE_STATUSES.includes(task.status))) {
      return;
    }
    const timer = window.setInterval(() => void refresh(), 3000);
    return () => window.clearInterval(timer);
  }, [open, refresh, tasks]);

  useEffect(() => {
    if (!open || !selectedTaskId) {
      setDetail(null);
      setPerformance(null);
      setTrace(null);
      return;
    }

    let disposed = false;
    setDetailLoading(true);
    setDetailError("");
    Promise.allSettled([
      getTask(selectedTaskId),
      getTaskPerformance(selectedTaskId),
      getTaskTrace(selectedTaskId)
    ])
      .then(([taskResult, performanceResult, traceResult]) => {
        if (disposed) {
          return;
        }
        if (taskResult.status === "rejected") {
          throw taskResult.reason;
        }
        setDetail(taskResult.value);
        setPerformance(
          performanceResult.status === "fulfilled" ? performanceResult.value : null
        );
        setTrace(traceResult.status === "fulfilled" ? traceResult.value : null);
      })
      .catch((error: unknown) => {
        if (!disposed) {
          setDetailError(error instanceof Error ? error.message : "任务详情加载失败");
        }
      })
      .finally(() => {
        if (!disposed) {
          setDetailLoading(false);
        }
      });

    return () => {
      disposed = true;
    };
  }, [open, selectedTaskId, selectedTaskUpdatedAt]);

  const versionByTaskId = useMemo(() => {
    const groups = new Map<string, TaskRecord[]>();
    tasks.forEach((task) => {
      groups.set(task.thread_id, [...(groups.get(task.thread_id) || []), task]);
    });
    const versions = new Map<string, number>();
    groups.forEach((items) => {
      items
        .sort((left, right) => left.created_at.localeCompare(right.created_at))
        .forEach((task, index) => versions.set(task.task_id, index + 1));
    });
    return versions;
  }, [tasks]);

  const visibleTasks = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    return tasks.filter((task) => {
      if (statusFilter !== "all" && task.status !== statusFilter) {
        return false;
      }
      if (!keyword) {
        return true;
      }
      return [task.query, task.task_id, task.thread_id].some((value) =>
        value.toLowerCase().includes(keyword)
      );
    });
  }, [search, statusFilter, tasks]);

  useEffect(() => {
    if (visibleTasks.some((task) => task.task_id === selectedTaskId)) {
      return;
    }
    setSelectedTaskId(visibleTasks[0]?.task_id || "");
  }, [selectedTaskId, visibleTasks]);

  async function runAction(task: TaskRecord, action: "retry" | "cancel") {
    setActionTaskId(task.task_id);
    setDetailError("");
    try {
      if (action === "retry") {
        await onRetry(task);
      } else {
        await onCancel(task);
      }
      await refresh();
    } catch (error) {
      setDetailError(error instanceof Error ? error.message : "任务操作失败");
    } finally {
      setActionTaskId("");
    }
  }

  const selectedVersion = detail ? versionByTaskId.get(detail.task_id) || 1 : 1;

  return (
    <Drawer
      className="task-history-drawer"
      destroyOnHidden
      onClose={onClose}
      open={open}
      placement="right"
      styles={{ body: { padding: 0 } }}
      title={
        <div className="history-drawer-title">
          <HistoryOutlined aria-hidden />
          <div>
            <strong>任务历史</strong>
            <span>持久化执行记录、报告版本与运行指标</span>
          </div>
        </div>
      }
      width="min(1120px, 100vw)"
    >
      <div className="history-workspace">
        <aside className="history-list-pane">
          <div className="history-filters">
            <Segmented
              block
              onChange={(value) => setScope(value as HistoryScope)}
              options={[
                { label: "全部会话", value: "all" },
                { label: "当前会话", value: "current" }
              ]}
              value={scope}
            />
            <div className="history-filter-row">
              <Select
                aria-label="按任务状态筛选"
                onChange={(value) => setStatusFilter(value as StatusFilter)}
                options={[
                  { label: "全部状态", value: "all" },
                  ...Object.entries(STATUS_META).map(([value, meta]) => ({
                    label: meta.label,
                    value
                  }))
                ]}
                value={statusFilter}
              />
              <Tooltip title="刷新任务历史">
                <Button
                  aria-label="刷新任务历史"
                  icon={<ReloadOutlined />}
                  loading={listLoading}
                  onClick={() => void refresh()}
                />
              </Tooltip>
            </div>
            <Input
              allowClear
              onChange={(event) => setSearch(event.target.value)}
              placeholder="搜索问题、Task ID 或 Thread ID"
              prefix={<SearchOutlined />}
              value={search}
            />
          </div>

          {listError ? <p className="history-error">{listError}</p> : null}

          <div className="history-list" aria-busy={listLoading}>
            {visibleTasks.length === 0 && !listLoading ? (
              <Empty description="暂无符合条件的历史任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              visibleTasks.map((task) => {
                const status = STATUS_META[task.status];
                const active = task.task_id === selectedTaskId;
                return (
                  <button
                    className={`history-task-card${active ? " history-task-card--active" : ""}`}
                    key={task.task_id}
                    onClick={() => setSelectedTaskId(task.task_id)}
                    type="button"
                  >
                    <div className="history-task-meta">
                      <Tag color={status.color}>{status.label}</Tag>
                      <span>报告 V{versionByTaskId.get(task.task_id) || 1}</span>
                      {task.task_id === currentTaskId ? <em>当前</em> : null}
                    </div>
                    <strong>{task.query}</strong>
                    <div className="history-task-foot">
                      <span>{formatDate(task.created_at)}</span>
                      <code>{shortId(task.task_id)}</code>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        <main className="history-detail-pane">
          {detailLoading ? (
            <div className="history-detail-loading">
              <Spin />
              <span>正在读取任务详情与观测数据</span>
            </div>
          ) : detail ? (
            <>
              <header className="history-detail-header">
                <div>
                  <div className="history-detail-eyebrow">
                    <Tag color={STATUS_META[detail.status].color}>
                      {STATUS_META[detail.status].label}
                    </Tag>
                    <span>报告版本 V{selectedVersion}</span>
                  </div>
                  <h2>{detail.query}</h2>
                  <div className="history-id-row">
                    <code title={detail.task_id}>TASK {detail.task_id}</code>
                    <code title={detail.thread_id}>THREAD {detail.thread_id}</code>
                  </div>
                </div>
                <div className="history-detail-actions">
                  {ACTIVE_STATUSES.includes(detail.status) ? (
                    <Popconfirm
                      cancelText="继续执行"
                      description="已完成的外部调用可能无法撤回。"
                      okText="确认取消"
                      onConfirm={() => void runAction(detail, "cancel")}
                      title="取消这个任务？"
                    >
                      <Button
                        danger
                        icon={<StopOutlined />}
                        loading={actionTaskId === detail.task_id}
                      >
                        取消
                      </Button>
                    </Popconfirm>
                  ) : (
                    <Button
                      icon={<RetweetOutlined />}
                      loading={actionTaskId === detail.task_id}
                      onClick={() => void runAction(detail, "retry")}
                      type="primary"
                    >
                      重新执行
                    </Button>
                  )}
                </div>
              </header>

              {detailError ? <p className="history-error">{detailError}</p> : null}

              {detail.status === "failed" ? (
                <FailureNotice
                  error={taskError(detail)}
                  onRetry={detail.error_retryable === false ? undefined : () => void runAction(detail, "retry")}
                  retryLoading={actionTaskId === detail.task_id}
                  taskId={detail.task_id}
                />
              ) : null}

              <section className="history-fact-grid" aria-label="任务执行摘要">
                <article>
                  <ClockCircleOutlined />
                  <span>执行耗时</span>
                  <strong>{performance ? `${performance.duration_seconds.toFixed(1)} 秒` : formatDuration(detail)}</strong>
                </article>
                <article>
                  <ThunderboltOutlined />
                  <span>Token</span>
                  <strong>{performance ? performance.token_usage.total_tokens.toLocaleString() : "--"}</strong>
                </article>
                <article>
                  <BranchesOutlined />
                  <span>Trace Span</span>
                  <strong>{trace ? trace.span_count : "--"}</strong>
                </article>
                <article>
                  <CloseCircleOutlined />
                  <span>工具错误</span>
                  <strong>
                    {performance
                      ? Object.values(performance.tool_error_counts).reduce((sum, count) => sum + count, 0)
                      : trace?.error_span_count ?? "--"}
                  </strong>
                </article>
              </section>

              <EvidencePanel taskId={detail.task_id} taskStatus={detail.status} />

              <section className="history-section">
                <div className="history-section-heading">
                  <div>
                    <span>OBSERVABILITY</span>
                    <h3>性能与调用摘要</h3>
                  </div>
                  {performance?.estimated_cost != null ? (
                    <strong>估算成本 ${performance.estimated_cost.toFixed(6)}</strong>
                  ) : null}
                </div>
                {performance || trace ? (
                  <div className="history-observability">
                    {performance ? (
                      <dl>
                        <div><dt>模型</dt><dd>{performance.provider} / {performance.model}</dd></div>
                        <div><dt>模型调用</dt><dd>{performance.model_call_count}</dd></div>
                        <div><dt>队列等待</dt><dd>{performance.queue_wait_seconds.toFixed(3)} 秒</dd></div>
                      </dl>
                    ) : null}
                    {trace ? (
                      <div className="history-trace-summary">
                        <span>调用类型</span>
                        <div>
                          {Object.entries(trace.operation_counts).map(([name, count]) => (
                            <Tag key={name}>{name} · {count}</Tag>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <p className="history-muted">任务结束后会生成 Token、成本、延迟和 Trace 摘要。</p>
                )}
              </section>

              <section className="history-section">
                <div className="history-section-heading">
                  <div>
                    <span>ARTIFACTS</span>
                    <h3>报告与产物</h3>
                  </div>
                  <strong>{detail.artifacts?.length || 0} 个文件</strong>
                </div>
                {detail.artifacts?.length ? (
                  <ul className="history-artifact-list">
                    {detail.artifacts.map((artifact) => (
                      <li key={artifact.artifact_id}>
                        <FileTextOutlined aria-hidden />
                        <div>
                          <strong title={artifact.name}>{artifact.name}</strong>
                          <span>{formatBytes(artifact.size_bytes)} · {formatDate(artifact.modified_at)}</span>
                        </div>
                        <Tooltip title="下载产物">
                          <Button
                            aria-label={`下载 ${artifact.name}`}
                            href={getDownloadUrl(artifact.relative_path)}
                            icon={<DownloadOutlined />}
                            shape="circle"
                          />
                        </Tooltip>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="history-muted">当前任务尚无可下载产物。</p>
                )}
              </section>

              <section className="history-section history-result-section">
                <div className="history-section-heading">
                  <div>
                    <span>RESULT</span>
                    <h3>最终回答</h3>
                  </div>
                </div>
                {detail.result ? (
                  <div className="history-result-scroll">
                    <MarkdownRenderer content={detail.result} />
                  </div>
                ) : detail.status === "failed" ? (
                  <p className="history-muted">该任务未生成最终回答，请参考上方失败说明与恢复建议。</p>
                ) : (
                  <p className="history-muted">任务完成后将在这里显示最终回答。</p>
                )}
              </section>
            </>
          ) : (
            <div className="history-detail-empty">
              <Empty description="选择一条任务查看详情" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            </div>
          )}
        </main>
      </div>
    </Drawer>
  );
}
