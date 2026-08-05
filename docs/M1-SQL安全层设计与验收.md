# M1 SQL 安全层设计与验收

> 实施日期：2026-08-03  
> 对应任务：M1-5 SQL 工具治理  
> 状态：已完成

## 1. 目标

将数据库安全边界从“提示词要求模型只写 SELECT”下沉到确定性的工具层。无论模型生成什么内容，只有通过 AST 校验和数据库只读执行策略的查询才能建立数据库执行链路。

本阶段保护的是机器人行业 Demo 数据库查询入口，默认只开放 7 张 `robot_*` 表。原药品教学表、系统表和其他数据库均不可由 Agent 访问。

## 2. 安全执行链路

```mermaid
flowchart LR
    A["模型生成 SQL"] --> B["长度与危险文本预检"]
    B --> C["SQLGlot MySQL AST 解析"]
    C --> D["单语句 + SELECT/受限 SHOW"]
    D --> E["表白名单 + 禁止跨库"]
    E --> F["危险函数/变量/锁/Hint 检查"]
    F --> G["强制 LIMIT"]
    G --> H["MySQL 只读事务 + 超时"]
    H --> I["fetchmany 行数限制"]
    I --> J["输出字符限制"]
```

任意一步失败都会返回 `SQL 安全策略拒绝：...`，且 AST 校验失败时不会创建数据库连接。

## 3. 已实现策略

| 风险 | 工具层策略 | 默认值 |
| --- | --- | --- |
| 写操作 | 只允许 `SELECT` 和受限 `SHOW`；拒绝 DML、DDL、事务与会话命令 | 强制 |
| 多语句绕过 | SQLGlot 解析后必须只有一个 AST 根节点 | 强制 |
| 越权表访问 | 仅开放 7 张机器人 Demo 表 | `SQL_ALLOWED_TABLES` |
| 跨库读取 | 任意带 database/catalog 限定符的表都拒绝 | 强制 |
| 服务端文件读取/写入 | 阻断 `LOAD_FILE`、`OUTFILE`、`DUMPFILE` | 强制 |
| 耗时或元数据函数 | 阻断 `SLEEP`、`BENCHMARK`、锁函数及用户/版本/数据库函数 | 强制 |
| 锁与会话状态 | 阻断 `FOR UPDATE`、变量、参数、事务和 `SET` | 强制 |
| 优化器绕过 | 阻断 Hint 和 MySQL 可执行注释 `/*! ... */` | 强制 |
| 返回行数过大 | 无 `LIMIT` 时自动注入，过大时下调 | 100 行 |
| 查询执行过久 | 设置 MySQL `MAX_EXECUTION_TIME` | 5,000 ms |
| 数据库纵深防御 | 每次查询运行在显式只读事务中，结束后回滚 | 强制 |
| 模型上下文膨胀 | `fetchmany` 二次限行并限制结果正文 | 20,000 字符 |

## 4. SHOW 白名单

允许：

- `SHOW TABLES`，返回结果会再次按表白名单过滤。
- `SHOW COLUMNS FROM <allowed_table>`。
- `SHOW INDEX FROM <allowed_table>`。
- `SHOW CREATE TABLE <allowed_table>`。

拒绝 `SHOW DATABASES`、`SHOW PROCESSLIST`、`SHOW VARIABLES`、跨库 SHOW 和非白名单表。

## 5. 配置

配置示例位于 `.env.example`：

```dotenv
SQL_ALLOWED_TABLES=robot_market_metrics,robot_companies,robot_customers,robot_company_financials,robot_products,robot_sales_orders,robot_inventory
SQL_MAX_ROWS=100
SQL_TIMEOUT_MS=5000
SQL_MAX_OUTPUT_CHARS=20000
SQL_MAX_QUERY_CHARS=10000
```

数值配置均有代码级硬边界。例如 `SQL_MAX_ROWS` 即使误配也不能超过 1,000。

## 6. 验收结果

纯单元测试覆盖：

- SELECT、CTE、UNION 和 LIMIT 改写。
- INSERT、UPDATE、DELETE、DROP、ALTER、TRUNCATE、CREATE、REPLACE。
- 多语句、跨库、系统库、非白名单表。
- 危险函数、变量、锁、Hint、可执行注释和文件输出。
- 受限 SHOW 允许/拒绝矩阵。
- 查询超时设置、只读事务、回滚和输出截断。
- 不安全 SQL 在数据库连接创建前被拒绝。

真实 MySQL 验收脚本确认：

```text
safe_select=OK
table_whitelist=OK
blocked=write
blocked=multiple
blocked=cross_database
blocked=non_whitelist
blocked=dangerous_function
blocked=locking
sql_security=OK
```

复现命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_sql_guard.py tests\test_db_tools_security.py -q
.\.venv\Scripts\python.exe -m scripts.check_sql_safety
```

## 7. 设计边界

- 当前 MySQL 本地 Demo 仍使用 `.env` 中已有的数据库账号，但每次 Agent 查询均进入只读事务。部署阶段还应创建仅具有 `SELECT` / `SHOW VIEW` 权限的专用应用账号，形成数据库权限层的第三道防线。
- 当前 7 张表全部为公开锚点或仿真数据，因此开放白名单表内的全部字段；真实企业数据接入时需要增加字段脱敏和列级授权。
- SQLGlot 负责语法树和策略校验，不替代 MySQL 自身的语义检查。字段拼错等普通 SQL 错误会以安全化错误信息返回。
- 查询超时能够限制大部分高成本 SELECT，但后续仍应结合数据库慢查询日志和可观测指标持续调整阈值。

## 8. 简历可表达成果

可描述为：基于 SQLGlot 构建 Agent SQL 安全网关，在工具层实现只读 AST 校验、表白名单、跨库与危险函数阻断、LIMIT 自动改写、MySQL 只读事务、超时和输出限额，并通过单元测试与真实 MySQL 攻击用例验证危险 SQL 拦截。
