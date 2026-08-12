# DeepResearch Copilot：证据驱动的多智能体深度研搜平台

DeepResearch Copilot 是一套面向复杂调研任务的通用 Agent 平台。它能够把自然语言问题拆解为研究计划，按需调用公开网络、结构化数据库、RAGFlow 私有知识库和用户上传文件，最终生成带证据引用、质量说明和可下载产物的研究报告。

平台不绑定某一个行业。仓库内置机器人行业数据、评测集和失败案例，作为可复现的参考 Demo；更换数据库表、知识库内容、领域提示词和评测集后，可以迁移到电商、金融、医药、制造、企业战略或其他研究场景。

> 本项目基于公开的 [`didilili/deepsearch-agents`](https://github.com/didilili/deepsearch-agents) 原型进行工程化二次开发。当前仓库重点展示任务平台、证据链、质量评测、自动恢复与可观测性等新增能力，并保留原项目来源说明。上游仓库当前未提供可识别的 LICENSE，公开发布或授权他人复用前应先向原作者确认许可范围。

## 核心能力

- **多 Agent 研究编排**：一个主研究 Agent 按任务需要调度网络搜索、数据库和 RAGFlow 子 Agent，并直接使用附件读取与报告生成工具。
- **多来源工具接入**：集成 DeepSeek、Tavily、MySQL、可选 RAGFlow，以及 PDF、Word、Excel、Markdown 文件处理。
- **证据驱动交付**：统一保存 Evidence、Claim 和 Citation，区分事实、推断与建议，支持结论和证据双向追溯。
- **报告质量治理**：通过确定性规则和 LLM Judge 检查引用覆盖、数字支撑、来源质量与表达规范。
- **限额自动恢复**：质量不通过且问题可恢复时，最多触发一次有工具预算限制的补检索。
- **持久化任务平台**：MySQL 保存任务状态、错误、产物、研究计划、证据、质量报告、Trace 和性能快照。
- **可观测性**：OpenTelemetry 记录任务、Agent、模型、工具和数据库调用链；Prometheus 输出运行指标。
- **研究工作台**：React 前端提供实时执行过程、任务历史、取消/重试、证据面板、性能摘要和产物下载。
- **安全边界**：SQLGlot AST 只读治理、表白名单、LIMIT/超时限制，以及 API、WebSocket 和 Trace 错误脱敏。
- **评测与回归**：内置 30 条固定研究任务、自动评分、版本化基线、回归门禁和失败案例复盘。

## 平台与行业 Demo 的关系

平台通用能力与参考场景相互独立：

| 层级 | 当前仓库提供 | 如何迁移到其他行业 |
| --- | --- | --- |
| Agent 编排 | 主 Agent + 网络/SQL/RAGFlow 子 Agent | 通常无需修改 |
| 公开检索 | Tavily | 调整问题和领域检索策略 |
| 结构化数据 | 机器人行业 7 张参考表 | 接入目标行业数据库并修改 SQL 白名单 |
| 私有知识库 | 电商、金融示例 PDF | 在 RAGFlow 中替换为目标行业资料 |
| 领域约束 | 通用 Prompt + 运行时研究计划 | 按需调整 `app/prompt/prompts.yml` |
| 质量与证据 | Evidence/Claim/Citation 与质量门禁 | 通常复用，可调整阈值和来源规则 |
| 离线评测 | 机器人行业 30 条参考任务 | 新增目标行业评测集和期望事实 |

机器人 Demo 的作用是提供开箱即用、可重复验证的业务环境，而不是限制平台只能研究机器人行业。

## 系统架构

```mermaid
flowchart TB
    User[用户] --> UI[React 研究工作台]
    UI -->|REST| API[FastAPI 任务服务]
    API -->|WebSocket 实时事件| UI

    API --> Runtime[进程内异步任务执行]
    Runtime --> Plan[结构化研究计划]
    Plan --> Main[主研究 Agent]

    Main --> WebAgent[网络搜索 Agent]
    Main --> DBAgent[数据库查询 Agent]
    Main --> KBAgent[RAGFlow Agent]
    Main --> FileTools[附件与报告工具]

    WebAgent --> Tavily[Tavily]
    DBAgent --> Guard[SQLGlot 安全层]
    Guard --> MySQL[(MySQL)]
    KBAgent --> RAGFlow[RAGFlow 可选服务]
    Main --> DeepSeek[DeepSeek]

    Tavily --> Evidence[Evidence 捕获]
    Guard --> Evidence
    Evidence --> MySQL

    Runtime --> Quality[Claim + 规则审查 + LLM Judge]
    Quality -->|必要时一次限额补检索| Main
    Quality --> Report[引用报告 Markdown/PDF]
    Runtime --> Observe[Trace、Token、成本与性能]
    Report --> Files[(任务产物目录)]
    Observe --> MySQL
```

更完整的调用链、代码职责和数据模型见 [改造后项目架构与代码说明](docs/改造后项目架构与代码说明.md)。

## 一次任务的执行流程

```text
提交研究问题
  → 创建 queued 任务并返回 task_id
  → 生成并持久化结构化研究计划
  → 主 Agent 按需调用子 Agent 与工具
  → Tavily / SQL 结果自动沉淀为 Evidence
  → 生成 Claim 及其与 Evidence 的引用关系
  → 规则检查 + LLM Judge
  → 必要时执行一次限额补检索并复审
  → 生成带引用 Markdown / PDF
  → 保存任务、产物、质量、Trace 和性能数据
  → 前端展示历史、证据、调用链与下载入口
```

## 技术栈

| 模块 | 技术 | 作用 |
| --- | --- | --- |
| Agent | DeepAgents 0.5.7、LangGraph、LangChain | 主从 Agent 编排、工具调用和结构化输出 |
| 模型 | DeepSeek OpenAI 兼容接口 | 研究计划、任务执行、Claim 和 LLM Judge |
| 网络搜索 | Tavily | 获取公开网页、新闻和政策资料 |
| 数据库 | MySQL 8.4、SQLGlot | 业务数据、平台数据和 SQL 安全治理 |
| 私有知识库 | RAGFlow（可选） | 内部非结构化资料问答 |
| 文件处理 | pypdf、python-docx、pandas、ReportLab | 读取附件并生成 Markdown/PDF |
| API | FastAPI、Uvicorn、WebSocket | 任务接口、后台执行和实时事件 |
| 前端 | React 19、TypeScript、Vite、Ant Design | 深度研搜工作台 |
| 可观测性 | OpenTelemetry、Prometheus | Trace、耗时、Token、成本和错误指标 |
| 质量保障 | Pytest、Ruff、自定义评测/回归运行器 | 自动测试、离线评测和退化阻断 |

## 项目结构

```text
deepsearch-agents-main/
├── app/
│   ├── agent/                 # 主 Agent、子 Agent、DeepSeek 和提示词加载
│   ├── api/                   # FastAPI、WebSocket、任务总编排和安全错误
│   ├── evidence/              # Evidence、Claim、Citation 模型与仓储
│   ├── research/              # 结构化计划和 Claim 生成
│   ├── reporting/             # 证据去重、排序和引用报告
│   ├── quality/               # 规则质量检查、LLM Judge 和限额恢复
│   ├── observability/         # OpenTelemetry、Prometheus 和性能成本
│   ├── tasking/               # 任务状态机、历史和产物持久化
│   ├── evaluation/            # 离线评测、评分、回归和运行度量
│   ├── tools/                 # Tavily、SQL、RAGFlow、附件和报告工具
│   ├── storage/               # MySQL 公共连接配置
│   ├── prompt/prompts.yml     # Agent 提示词
│   └── ragflow/rag_config.py  # 可选 RAGFlow 配置
├── frontend/                  # React 深度研搜工作台
├── data/robotics_demo/        # 可替换的机器人参考数据和评测集
├── docker/                    # MySQL Compose 与平台建表 SQL
├── docs/
│   ├── knowledge_base/        # 可导入 RAGFlow 的电商/金融示例资料
│   └── M*.md                  # 各阶段设计与验收记录
├── scripts/                   # 依赖检查、评测、回归和持久化验证
├── tests/                     # 自动化测试
├── .env.example              # 配置模板，不包含真实密钥
├── pyproject.toml            # Python 依赖
└── frontend/package.json     # 前端依赖和命令
```

## 快速开始

### 1. 环境要求

- Python 3.12
- `uv`
- Docker Desktop 与 Docker Compose
- Node.js 与 `pnpm`
- DeepSeek API Key
- Tavily API Key（需要联网搜索时）
- RAGFlow 服务与 API Key（需要私有知识库时，可选）

### 2. 创建独立后端环境

```powershell
uv sync
```

项目依赖安装在仓库自己的 `.venv` 中，不使用 Conda `base` 环境。也可以使用锁定依赖：

```powershell
uv sync --frozen
```

### 3. 配置环境变量

```powershell
Copy-Item .env.example .env
```

至少填写：

```dotenv
DEEPSEEK_API_KEY=你的密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-v4-flash

TAVILY_API_KEY=你的密钥

MYSQL_USER=root
MYSQL_PASSWORD=root
MYSQL_DATABASE=deepsearch_db
MYSQL_HOST=localhost
MYSQL_PORT=3307
```

不要将 `.env` 提交到 Git；仓库的 `.gitignore` 已默认排除它。

### 4. 启动 MySQL

```powershell
docker compose --env-file .env -f docker/docker-compose.yaml up -d mysql
docker compose --env-file .env -f docker/docker-compose.yaml ps
```

容器首次创建数据卷时会：

- 导入 `data/robotics_demo/mysql/robotics_demo.sql` 参考业务数据；
- 创建任务、产物、计划、证据、质量、Trace 和性能表。

已有数据卷不会自动重新执行初始化 SQL。需要手动补导机器人 Demo 时，参考 [机器人 Demo 数据说明](data/robotics_demo/README.md)。

### 5. 启动后端

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.api.server:app --host 0.0.0.0 --port 8000 --reload
```

检查健康状态：

```powershell
Invoke-RestMethod http://localhost:8000/health
```

### 6. 启动前端

```powershell
Set-Location frontend
pnpm install
pnpm dev
```

浏览器访问 `http://localhost:5173`。前端默认连接：

```text
REST:      http://localhost:8000
WebSocket: ws://localhost:8000
```

如需修改后端地址，可复制 `frontend/.env.example` 为 `frontend/.env.local`。

## 参考任务

平台既可以使用仓库内置机器人 Demo，也可以分析网络资料、知识库或上传附件。

### 结构化数据库研究

```text
结合产品、订单和库存数据，找出高需求但存在缺货风险的产品，
分析其收入、毛利和交付表现，并给出补货与市场投入建议。
```

### 公开网络研究

```text
检索一个目标行业最近一年的市场变化、主要竞争者和政策影响，
区分事实与推断，输出带来源链接的研究报告。
```

### 私有知识库研究

```text
结合 RAGFlow 中的内部白皮书和公开资料，
总结公司当前机会、主要风险和下一阶段行动建议。
```

### 上传附件研究

```text
读取我上传的 PDF 和 Excel，提取关键指标、口径差异和信息缺口，
再结合公开资料生成一份带证据引用的 Markdown/PDF 报告。
```

## 主要 API

| 接口 | 说明 |
| --- | --- |
| `GET /health` | 模型、外部集成和 MySQL 仓储健康状态 |
| `POST /api/task` | 创建异步研究任务 |
| `GET /api/tasks` | 查询任务历史 |
| `GET /api/tasks/{task_id}` | 查询任务详情和终态 |
| `POST /api/tasks/{task_id}/cancel` | 取消活动任务 |
| `GET /api/tasks/{task_id}/plan` | 查询结构化研究计划 |
| `GET /api/tasks/{task_id}/evidence` | 查询任务 Evidence |
| `GET /api/tasks/{task_id}/claims` | 查询 Claim 和引用关系 |
| `GET /api/tasks/{task_id}/quality` | 查询质量报告 |
| `GET /api/tasks/{task_id}/quality-review` | 查询规则/Judge/恢复周期 |
| `GET /api/tasks/{task_id}/citation-report` | 查询引用报告清单 |
| `GET /api/tasks/{task_id}/trace` | 查询 OpenTelemetry 调用树 |
| `GET /api/tasks/{task_id}/performance` | 查询 Token、成本和性能 |
| `GET /api/metrics/summary` | 查询历史任务性能汇总 |
| `GET /metrics` | Prometheus 文本指标 |
| `POST /api/upload` | 上传研究附件 |
| `GET /api/files`、`GET /api/download` | 列出和下载任务产物 |
| `WS /ws/{thread_id}` | 实时任务事件 |

FastAPI 启动后可访问 `http://localhost:8000/docs` 查看完整 OpenAPI 文档。

## 测试与验证

### 后端测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### Ruff

```powershell
.\.venv\Scripts\python.exe -m ruff check app scripts tests
```

### 前端构建

```powershell
Set-Location frontend
pnpm build
```

### 外部依赖检查

```powershell
.\.venv\Scripts\python.exe -m scripts.check_deepseek
.\.venv\Scripts\python.exe -m scripts.check_tavily
.\.venv\Scripts\python.exe -m scripts.check_robotics_db
.\.venv\Scripts\python.exe -m scripts.check_sql_safety
```

### 离线评测与回归

```powershell
.\.venv\Scripts\python.exe -m scripts.validate_evaluation_dataset
.\.venv\Scripts\python.exe -m scripts.run_evaluation --help
.\.venv\Scripts\python.exe -m scripts.run_regression_gate --help
```

评测设计和当前结果见 `docs/M3-*` 系列文档。

## 如何迁移到其他行业

### 1. 替换结构化业务数据

1. 接入目标 MySQL 数据库或增加初始化 SQL；
2. 在 `.env` 中配置数据库连接；
3. 将 `SQL_ALLOWED_TABLES` 改为目标行业允许查询的表；
4. 将 `SQL_EVIDENCE_DATA_ORIGIN` 设置为 `internal`、`public` 或 `synthetic`；
5. 更新数据库子 Agent 的领域说明和 SQL 示例。

SQL 安全层不会因为换行业而失效：写操作、跨库访问、多语句和超量查询仍会被阻断。

### 2. 替换私有知识库

1. 在 RAGFlow 中创建目标行业 Dataset 和 Chat Assistant；
2. 导入目标行业 PDF、Word 等资料；
3. 配置 `RAGFLOW_API_URL` 和 `RAGFLOW_API_KEY`；
4. 按业务需要调整知识库子 Agent 的路由描述。

仓库保留的 `docs/knowledge_base/` 电商和金融 PDF 可以用于验证 RAGFlow 接入。

### 3. 调整领域 Prompt

修改 `app/prompt/prompts.yml`，重点调整：

- 领域术语和统计口径；
- 必须优先使用的数据源；
- 禁止无证据断言的高风险内容；
- 报告结构和目标读者。

### 4. 建立目标行业评测集

参考 `data/robotics_demo/evaluation/`，为目标行业准备：

- 固定任务；
- 期望来源类型；
- 关键事实和匹配规则；
- 安全与拒答案例；
- 回归阈值和失败案例。

这一步可以证明迁移后系统仍然可靠，而不仅是“换一批 Prompt”。

## 当前能力边界

当前版本适合本地实战、作品集演示，以及单用户或受信任网络内的研究任务。下列生产化能力尚未完成：

- Redis 与独立 Worker，当前长任务仍由 FastAPI 进程内协程执行；
- 任务幂等键、完整自动退避重试和任务总超时；
- JWT 登录、用户/工作区授权和多租户隔离；
- UUID 上传存储名、MIME/后缀双校验、文件大小和 PDF 页数限制；
- LangGraph 检查点数据库持久化；
- RAGFlow 和上传附件的全量自动 Evidence 捕获；
- HTTPS、集中日志、告警和生产容器编排。

因此，不应在没有额外安全建设的情况下直接开放为公网多用户服务。

## 开源与简历说明

- 本项目是在公开源码原型基础上的工程化二次开发，应保留原仓库链接与署名；上游当前没有可识别的 LICENSE，公开发布前需要确认其许可范围，不应擅自为原有代码补选许可证。
- 个人改造重点包括任务持久化、SQL 治理、证据链、质量门禁、评测回归、自动恢复、可观测性和产品工作台。
- 简历中的成功率、引用覆盖、延迟和成本数据应来自实际评测输出。
- 真实 `.env`、运行产物、日志、虚拟环境和 `node_modules` 已由 `.gitignore` 排除。

详细改造路线与验收记录见 [企业深度调研智能体平台改造方案](docs/企业深度调研智能体平台改造方案.md)。
