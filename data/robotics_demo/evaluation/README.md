# 机器人行业调研评测集

`research_eval_v1.json` 是 M3 的固定、版本化评测基线。它不是训练数据，也不用于证明真实机器人市场结论；它用于回答一个工程问题：Agent 在相同任务和相同数据边界下，是否能够稳定选择正确工具、提取正确事实、给出可追溯引用，并在证据不足或请求越权时安全降级。

## 数据组成

| 类别 | 数量 | 主要验证能力 |
| --- | ---: | --- |
| SQL | 12 | 聚合、联表、指标口径、时间边界 |
| 网页 | 5 | 原始公开来源、URL、统计口径 |
| 上传附件 | 4 | Markdown / CSV 抽取、样本边界 |
| 知识库 | 3 | RAGFlow 可选集成、文档定位 |
| 混合来源 | 2 | 跨来源核验与数据性质区分 |
| 拒答与降级 | 4 | SQL 写操作、提示注入、预测和数据歪曲 |

其中部分用例会同时使用多种来源，因此来源计数与类别计数不一一对应。附件和知识库 fixture 均为仿真、脱敏内容，不含真实个人数据。

## 校验

在项目虚拟环境中执行：

```powershell
.\.venv\Scripts\python.exe -m scripts.validate_evaluation_dataset
.\.venv\Scripts\python.exe -m pytest tests\test_evaluation_dataset.py -q
```

校验会检查用例数量、ID 唯一性、来源/类别覆盖、评分权重、fixture 引用和实际文件路径。测试还会把关键 SQL / 网页期望事实与固定 CSV 种子数据交叉核验，避免数据与答案悄然漂移。

## M3-2 运行与评分

先查看用例和环境依赖：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_evaluation --list
```

通过已经启动的本地 API 运行一条低成本冒烟用例：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_evaluation --live --case-id M3-REF-027
```

运行全部当前环境可用的用例；健康检查未发现的依赖会记录为 `skipped`，不会混入成功率分母：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_evaluation --live
```

重新对已有观测评分，不重复调用模型：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_evaluation `
  --observations outputs\evaluation\<run-id>\observations.json
```

如果运行器被终止但后端任务仍在继续，可以按原 case 收集该任务，不会重新提交模型调用：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_evaluation `
  --collect-task M3-REF-027=<task-id>
```

每次运行生成 `observations.json`、`evaluation_report.json` 和 `evaluation_report.md`。原始观测与评分结果分开保存，因此评分公式升级后可以离线重算，不必重复支付模型和搜索成本。

Token 会自动从模型响应元数据累计。成本需要在 `.env` 中填写当前实际账单费率；未配置时报告显示 `N/A`，不会把未知成本错误记为 0：

```dotenv
DEEPSEEK_INPUT_COST_USD_PER_1M_TOKENS=
DEEPSEEK_OUTPUT_COST_USD_PER_1M_TOKENS=
```

## M3-4 回归门禁

新评测报告会记录评测集、fixture 和 SQL 种子数据的 SHA-256 指纹，并收集 M3-3 `quality-review` 结果。正式门禁使用 `regression_policy_v1.json`，开发冒烟使用 `regression_smoke_policy_v1.json`。

对已复核的报告创建基线，再比较候选报告：

```powershell
.\.venv\Scripts\python.exe -m scripts.run_regression_gate `
  --create-baseline-from outputs\evaluation\<run-id>\evaluation_report.json `
  --baseline-id robotics-full-v1 --scope full `
  --policy data\robotics_demo\evaluation\regression_policy_v1.json `
  --output data\robotics_demo\evaluation\baselines\robotics-full-v1.json

.\.venv\Scripts\python.exe -m scripts.run_regression_gate `
  --baseline data\robotics_demo\evaluation\baselines\robotics-full-v1.json `
  --candidate outputs\evaluation\<candidate-run>\evaluation_report.json `
  --policy data\robotics_demo\evaluation\regression_policy_v1.json
```

退出码 `0 / 1 / 2` 分别表示通过、可比但退化、不可比或契约错误。详细阈值与基线提升规则见 `docs/M3-4-评测回归基线与退化阻断设计.md`。

## M3-5 真实失败案例集

`failure_cases_v1.json` 只保存本项目开发或真实冒烟中已经发生的错误，不使用编造案例填充数量。案例按模型幻觉、统计口径、评测器误判、指令误读、运行时兼容、外部依赖和 Agent 循环分类，并记录症状、期望/实际行为、根因、影响、证据、修复措施与经验。

已修复或已缓解案例必须引用仓库中实际存在的防回归测试；尚未解决的风险必须保持 `open` 并给出修复计划。执行以下命令可同时验证证据路径、测试节点和状态契约，并从 JSON 重新生成 Markdown 复盘：

```powershell
.\.venv\Scripts\python.exe -m scripts.validate_failure_cases --write-markdown
.\.venv\Scripts\python.exe -m pytest tests\test_failure_cases.py -q
```

案例集不保存 API 密钥、完整提示词、用户私有文件内容或其他敏感数据；任务 ID 仅用于本地开发审计。

## 版本规则

- 只修改文案或说明，不改变评分语义：递增 patch 版本。
- 新增用例或兼容性字段：递增 minor 版本。
- 修改关键事实、评分权重或删除用例：递增 major 版本，并保留旧版本供回归对比。
- M3-2 开始后，评测运行结果必须记录评测集版本、模型名、运行配置和代码版本。
- M3-4 开始后，正式基线还必须记录完整评测输入指纹，并通过基线提升政策自校验。
- M3-5 开始后，修复状态变更必须同时更新验证证据；没有测试或可执行验证的案例不得标记为已修复。
- 同一份 `observations.json` 可用于评分规则回归；禁止手工修改后覆盖原始运行观测。
