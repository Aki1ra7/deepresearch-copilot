# M2-2 检索与 SQL 证据化设计

> 状态：已完成  
> 完成日期：2026-08-04  
> 范围：Tavily、MySQL 工具结果标准化，自动归属任务并持久化 Evidence

## 1. 目标

M2-1 已经定义了 Evidence，但工具仍只把自由文本交给 Agent。M2-2 将工具执行链路改造成：

```text
task_id ContextVar
      ↓
Tavily / 只读 SQL 工具
      ↓
原始工具结果 ─────────────→ Agent 继续分析
      ↓
Evidence 标准化与校验
      ↓
MySQL research_evidence
      ↓
证据 ID 返回 Agent + 监控事件 + 查询 API
```

这保证“给模型看的内容”和“系统保存的可验证证据”来自同一次工具调用。

## 2. 网页证据化

`internet_search` 成功后，会将 Tavily `results` 中每个有效结果保存为独立 Evidence：

- `source_type=web`；
- `data_origin=public`；
- 保存标题、URL、正文摘要、发布时间和获取时间；
- 保存原搜索词、主题、结果排名、Tavily 相关度分数和响应时间；
- Tavily 相关度分数存入 metadata，不误当作来源可信度；
- URL 或正文缺失的结果跳过并产生明确 warning。

工具原始响应保持不变，额外增加：

```json
{
  "evidence_capture": {
    "status": "recorded",
    "source_type": "web",
    "recorded_count": 2,
    "evidence_ids": ["...", "..."],
    "warnings": []
  }
}
```

## 3. SQL 证据化

`get_table_data` 和 `execute_sql_query` 成功后，每次生成一条数据库 Evidence：

- 保存用户请求 SQL 和安全层重写后实际执行的 SQL；
- 保存引用表、语句类型、返回行数和 LIMIT 是否被重写；
- 保存行数截断、字符截断和 Evidence 摘录截断状态；
- 结果以 CSV 摘要形式保存；
- 工具返回正文末尾附加 `[证据ID: ...]`。

`list_sql_tables` 只用于发现数据库结构，不构成报告业务事实，因此不生成 Evidence。失败或被安全策略拒绝的 SQL 也不生成证据。

### 3.1 数据性质策略

机器人 Demo 的 SQL Evidence 默认：

```text
SQL_EVIDENCE_DATA_ORIGIN=synthetic
```

这是保守策略：即使 `robot_market_metrics` 含有少量公开锚点，也不会因为查询条件复杂而把混合结果错误标记为公开真实数据。公开锚点的来源 URL 仍保留在查询结果中，后续可通过网页证据单独验证。

接入真实企业内部数据库时，应显式改为：

```text
SQL_EVIDENCE_DATA_ORIGIN=internal
```

## 4. 失败语义

证据落库失败不会吞掉已经成功获得的工具结果，否则一次短暂的证据库故障会让检索结果完全丢失。但系统不会静默忽略失败：

- SQL 返回值附加“证据记录警告”；
- Tavily 的 `evidence_capture.status` 标记为 `partial` 或 `failed`；
- WebSocket/控制台发送 `evidence_warning` 监控事件；
- M2-5 质量门禁将阻止没有持久化证据的确定性事实进入最终报告。

## 5. 核心代码

| 文件 | 作用 |
| --- | --- |
| `app/evidence/capture.py` | Tavily/SQL 标准化、任务归属和写入结果 |
| `app/storage/mysql.py` | 从工具模块下沉的共享 MySQL 配置，解除循环依赖 |
| `app/tools/tavily_tool.py` | 网页搜索成功后逐条写入 Evidence |
| `app/tools/db_tools.py` | SQL 执行元数据采集、证据写入和 ID 返回 |
| `app/api/context.py` | 深层工具可读取的 task_id ContextVar |
| `app/api/monitor.py` | `evidence_captured` / `evidence_warning` 事件 |
| `scripts/check_tool_evidence_capture.py` | 真实 Tavily + MySQL 联合验收 |

## 6. 验收结果

真实联合验收：

```text
sql_tool_capture=OK
sql_evidence_count=1
sql_origin=synthetic
tavily_tool_capture=OK
web_evidence_count=2
m2_2_tool_evidence=OK
probe_cleanup=OK
```

已验证：

- SQL 安全层重写后的实际查询被记录；
- SQL 工具返回证据 ID；
- 机器人 SQL 数据被标记为 `synthetic`；
- Tavily 两条有效结果生成两条带 URL 的网页 Evidence；
- 工具执行与 Evidence 使用同一个任务 ID；
- 探针任务删除后证据自动级联清理；
- 无任务上下文的独立工具调试不会误写入其他任务。

### 6.1 真实 Agent 端到端验证

通过运行中的 FastAPI 提交真实 DeepSeek 任务，要求数据库子智能体查询订单数量和日期范围：

```text
task_id=cbb0602b-fadb-4c27-bbb1-b0acd2e480cb
task_status=succeeded
database_evidence_count=2
data_origin=synthetic
m2_2_agent_context_e2e=OK
```

该任务先预览 `robot_sales_orders`，再执行聚合查询，最终回答保留两条真实 Evidence ID，并正确返回 720 条订单、2024-01-01 至 2026-06-29 的日期范围。这证明 `task_id` 已成功穿过 FastAPI、主 Agent、数据库子 Agent 和同步 SQL 工具执行链路。

质量门禁：`95 passed`，Ruff、`pip check` 和 `uv lock --check` 均通过。

## 7. 当前边界与下一步

M2-2 只负责“工具结果成为证据”，尚未自动生成 Claim，也没有验证最终报告每条结论是否引用 Evidence。

下一步 M2-3 将实现结构化研究计划、事实/推断/建议 Claim 生成，以及 Claim 与 Evidence 的支持关系。

> 进度更新：上述 M2-3 工作已于 2026-08-04 完成，详见 `docs/M2-3-研究计划与结论关联设计.md`。
