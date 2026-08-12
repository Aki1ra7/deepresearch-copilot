import {
  DisconnectOutlined,
  ExclamationCircleOutlined,
  RetweetOutlined,
  SafetyCertificateOutlined
} from "@ant-design/icons";
import { Button, Tag } from "antd";
import type { UserFacingError } from "../types";

interface FailureNoticeProps {
  compact?: boolean;
  error: UserFacingError;
  onRetry?: () => void;
  retryLoading?: boolean;
  taskId?: string;
}

const CATEGORY_LABELS: Record<string, string> = {
  configuration: "配置问题",
  model: "模型服务",
  integration: "外部服务",
  database: "数据库",
  file: "文件处理",
  quality: "质量门禁",
  service: "服务状态",
  request: "请求问题",
  connection: "连接状态",
  internal: "任务执行",
  client: "客户端请求"
};

export function FailureNotice({
  compact = false,
  error,
  onRetry,
  retryLoading = false,
  taskId
}: FailureNoticeProps) {
  const connectionError = error.category === "connection";
  const Icon = connectionError ? DisconnectOutlined : ExclamationCircleOutlined;

  return (
    <section className={`failure-notice${compact ? " failure-notice--compact" : ""}`}>
      <div className="failure-notice-icon">
        <Icon aria-hidden />
      </div>
      <div className="failure-notice-copy">
        <div className="failure-notice-tags">
          <Tag color={connectionError ? "gold" : "red"}>
            {CATEGORY_LABELS[error.category] || "任务异常"}
          </Tag>
          <code>{error.code}</code>
        </div>
        <strong>{error.message}</strong>
        <p>{error.suggestion}</p>
        {taskId ? (
          <span className="failure-task-id">
            <SafetyCertificateOutlined />
            排查标识：{taskId}
          </span>
        ) : null}
      </div>
      {error.retryable && onRetry ? (
        <Button
          className="failure-retry-button"
          icon={<RetweetOutlined />}
          loading={retryLoading}
          onClick={onRetry}
        >
          重新执行
        </Button>
      ) : null}
    </section>
  );
}
