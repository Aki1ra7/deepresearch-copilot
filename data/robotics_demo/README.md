# DeepSearch 机器人行业 Demo 数据集

这是一套为 Agent 实战项目准备的关系型业务数据，兼顾行业研究、企业分析、销售诊断、库存预警和多表 SQL 查询。

## 数据边界

- 公开事实：仅 `robot_market_metrics` 中 `is_synthetic = 0` 的 4 条公开锚点。
- 仿真数据：企业、客户、产品、财务、销售订单、库存，以及市场规划指数。
- 仿真主体名称均带“仿真”标记，不对应现实企业或客户。
- 仿真数据只能用于系统演示、测试和作品集，不能用于投资、采购或市场规模判断。

## 表与记录数

| 表 | 记录数 | 作用 |
| --- | ---: | --- |
| robot_market_metrics | 28 | 公开市场锚点与仿真规划指数 |
| robot_companies | 10 | 企业主数据 |
| robot_customers | 60 | 客户主数据 |
| robot_company_financials | 18 | 6 家企业 × 3 个财年 |
| robot_products | 24 | 产品规格和价格 |
| robot_sales_orders | 720 | 2024-01 至 2026-06 的订单明细 |
| robot_inventory | 24 | 2026-06-30 库存快照 |

## 文件

- `structured/*.csv`：每张表一个 UTF-8 BOM CSV，可直接查看或导入分析工具。
- `mysql/robotics_demo.sql`：MySQL 8 表结构、索引、外键和幂等种子数据。
- `dataset_manifest.json`：版本、生成种子和行数清单。
- `../../outputs/robotics-demo-dataset-20260727/机器人行业Demo数据集.xlsx`：格式化工作簿，订单与库存派生字段使用公式。

## MySQL 导入

请先启动 Docker Desktop。首次创建 Docker 数据卷时，`docker/docker-compose.yaml` 会自动执行该 SQL。在项目根目录执行：

```powershell
docker compose --env-file .env -f docker/docker-compose.yaml up -d mysql
docker compose --env-file .env -f docker/docker-compose.yaml ps
```

已有数据卷不会自动重跑初始化脚本。以下命令是幂等导入，可用于首次启动后的明确补导入，也可安全重复执行：

```powershell
docker compose --env-file .env -f docker/docker-compose.yaml exec -T mysql sh -lc 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" deepsearch_db < /docker-entrypoint-initdb.d/02-init-robotics.sql'
docker compose --env-file .env -f docker/docker-compose.yaml exec -T mysql sh -lc 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" deepsearch_db -e "SELECT COUNT(*) AS robot_orders FROM robot_sales_orders;"'
```

导入命令直接读取容器中的只读挂载文件，可避免 Windows PowerShell 管道编码导致中文数据乱码。

导入后可以验证：

```sql
SELECT COUNT(*) FROM robot_sales_orders;
SELECT sales_region, ROUND(SUM(net_revenue_cny), 2) AS revenue
FROM robot_sales_orders
GROUP BY sales_region
ORDER BY revenue DESC;
```

## 适合 Agent 演示的问题

1. 结合公开行业指标和内部订单，判断哪个区域、行业和产品类型最值得投入。
2. 分析各产品收入、毛利率、交付周期和退货情况，识别高增长低利润产品。
3. 联查订单与库存，找出高需求但面临缺货风险的产品。
4. 比较 6 家仿真企业三年收入、研发投入和海外收入变化。

## 公开锚点来源

- 国家统计局：https://www.stats.gov.cn/sj/zxfb/202502/t20250228_1958817.html
- International Federation of Robotics：https://ifr.org/worldrobotics/report-2025

使用公开锚点时，应回到原始页面复核定义、年份和统计口径。
