# M4-1 OpenTelemetry 全链路追踪设计

> 状态：已完成  
> 完成日期：2026-08-09  
> 范围：任务、Agent、模型、工具、MySQL 与质量审查调用链

## 1. 目标与验收结论

M4-1 将此前分散的 WebSocket 事件和任务级计数升级为 OpenTelemetry 父子 Span。每个持久化研究任务拥有一个根 Trace，可通过 `task_id` 查询完整调用树、每步起止时间、耗时、状态和错误类型。

已经完成：

- 使用官方 `opentelemetry-api` / `opentelemetry-sdk` 1.44.0 手工插桩。
- 使用 W3C 兼容的 32 位十六进制 `trace_id` 和 16 位 `span_id`。
- 自定义 MySQL Span Exporter，不依赖外部观测平台即可本地演示。
- LangChain callback 记录 DeepSeek 模型真实调用耗时和 Token，不保存消息正文。
- 工具装饰器记录 Web、知识库、SQL、附件和报告工具耗时。
- SQL 工具生成独立的 MySQL Client Span，研究计划持久化也有数据库 Span。
- `GET /api/tasks/{task_id}/trace` 返回扁平 Span 重建后的父子调用树。
- WebSocket 监控事件增加当前 `trace_id` / `span_id`，便于前后端关联。

## 2. 调用树

```text
research.task                         task
├─ research.plan                      planning
│  ├─ gen_ai.chat                     model
│  └─ db.mysql.research_plan.insert   database
├─ agent.deep_research                agent
│  ├─ gen_ai.chat                     model
│  ├─ agent.subagent                  agent
│  └─ tool.execute_sql_query          tool
│     └─ db.mysql.SELECT              database
└─ quality.review_cycle               quality
   ├─ gen_ai.chat                     model（Claim / Judge）
   └─ 报告、规则审查与持久化步骤
```

同一任务发生一次限额补检索时，第二个 `agent.deep_research` 和第二轮 `quality.review_cycle` 仍处于同一个根 Trace 下，可直接比较两轮耗时。

## 3. Span 数据契约

MySQL 表 `research_trace_spans` 保存以下字段：

| 字段 | 用途 |
| --- | --- |
| `trace_id` / `span_id` / `parent_span_id` | Trace 唯一标识与父子关系 |
| `task_id` / `thread_id` | 业务任务和会话关联 |
| `span_name` / `span_kind` | 操作名称与 OpenTelemetry SpanKind |
| `status_code` / `status_message` | `unset / ok / error` 和脱敏错误类型 |
| `started_at` / `ended_at` / `duration_ms` | 每步时间与实际耗时 |
| `attributes_json` | 白名单结构化属性 |
| `events_json` | 有界、脱敏的 Span 事件 |

表通过外键关联 `research_tasks`，删除临时或过期任务时对应 Span 会级联清理。`task_id + started_at`、`trace_id + started_at` 和任务错误状态均建立索引。

## 4. 隐私与安全边界

Trace 采用“白名单属性”而不是序列化函数参数：

- 允许：任务/会话 ID、模型名、工具名、数据库操作类型、Token 数量、来源数量、质量轮次、耗时和状态。
- 禁止：用户问题、完整 Prompt、模型回答、SQL 正文、搜索结果、文件内容和附件路径正文。
- 异常仅保存异常类型和最多 1000 字符的脱敏摘要。
- `api_key`、`authorization`、`password`、`secret`、`token` 和常见 `sk-*` 值会替换为 `[REDACTED]`。
- Exporter 写入失败只记录安全摘要，不使已经运行的研究任务失败。

## 5. API 使用

```http
GET /api/tasks/{task_id}/trace?limit=2000
```

主要返回字段：

- `status`：`no_data / in_progress / completed`；
- `trace_ids`、`span_count`、`error_span_count`；
- `total_duration_ms` 和按 `operation.type` 汇总的 `operation_counts`；
- `roots`：递归父子调用树，每个节点包含 Span 与 children。

```powershell
Invoke-RestMethod http://localhost:8000/api/tasks/<task_id>/trace |
  ConvertTo-Json -Depth 12
```

## 6. 本地验收

```powershell
.\.venv\Scripts\python.exe -m scripts.check_trace_persistence
.\.venv\Scripts\python.exe -m pytest tests\test_observability_tracing.py `
  tests\test_trace_schema.py tests\test_trace_api.py -q
```

真实 MySQL 冒烟会创建临时任务，持久化一个根 Span 和一个规划子 Span，验证父子关系后删除临时任务。2026-08-09 实测结果：`trace_persistence=OK`，2 个 Span，MySQL 写入、读取和级联清理正常。

全量后端验收：184 项测试通过；Ruff、依赖完整性、M3 数据集与回归门禁均通过。

## 7. 核心文件

| 文件 | 职责 |
| --- | --- |
| `app/observability/tracing.py` | TracerProvider、脱敏 Exporter、上下文、装饰器和 LangChain callback |
| `app/observability/models.py` | Span、递归调用树和任务 Trace 报告契约 |
| `app/observability/repository.py` | MySQL/内存仓储与调用树数据访问 |
| `docker/mysql/07-init-trace-store.sql` | 生产一致的 Trace 表迁移 |
| `app/api/server.py` | 根 Trace、阶段插桩、生命周期初始化与查询 API |
| `scripts/check_trace_persistence.py` | 真实 MySQL Trace 冒烟 |

## 8. 当前边界与下一步

- 当前使用同步 `SimpleSpanProcessor` 确保任务结束后立即可查；大吞吐生产环境应切换为 Batch Processor + OTLP Collector。
- 当前是单 API 进程内的上下文传播；M1-2 引入 Worker 后需要在消息队列中传播 W3C `traceparent`。
- M3-F-009 的主 Agent 全局工具预算仍未解决。Trace 会让重复调用和耗时可见，但可见性不等于限额控制。
- M4-2 已基于这些 Span 和现有 Token 统计实现延迟、工具错误、成本覆盖率与队列等待指标；后续 M4-3 将在任务历史页展示这些数据。

## 9. 参考

- OpenTelemetry Python 手工插桩：https://opentelemetry.io/docs/languages/python/instrumentation/
- OpenTelemetry Python Exporter：https://opentelemetry.io/docs/languages/python/exporters/
