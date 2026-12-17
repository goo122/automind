# M8 交付验收报告（二期汽车业务扩展能力）

## 1. 交付范围与架构实现

Milestone M8 在 M0–M7 强隔离、多租户 RLS 与 DeepSeek 接入基线上，正式交付了架构文档预留的三大二期汽车业务核心能力，同时保持 3 条 `import-linter` 架构边界合约 **0 违例**、全部新增表强制 `ENABLE + FORCE ROW LEVEL SECURITY`。

### 1.1 数据模型扩展（Alembic `0008_m8_ocr_text2sql_agent`）
- 迁移脚本：`backend/migrations/versions/0008_m8_ocr_text2sql_agent.py`（自 `0007_m6_usage_deepseek` 升级至 `0008_m8_ocr_text2sql_agent`）。
- 新增 6 张受租户与项目级强制 RLS（`p_definer_*` / `p_api_*` / `p_worker_*`）保护的业务表：
  1. `public.ocr_review_tasks`（OCR 人工复核队列）
  2. `public.analytics_vehicle_inventory`（车辆查定与库存事实表）
  3. `public.analytics_auction_deals`（拍卖成交明细事实表）
  4. `public.analytics_warranty_claims`（售后质保理赔事实表）
  5. `public.agent_tool_approvals`（智能体写操作人工审批台账）
  6. `public.after_sales_work_orders`（经批准生效的售后工单表）
- 新增 3 个 PostgreSQL `WITH (security_invoker = true)` 只读分析视图并授予 `automind_api` `SELECT` 权限：
  - `public.v_analytics_vehicle_inventory`
  - `public.v_analytics_auction_deals`
  - `public.v_analytics_warranty_claims`
- `backend/app/cli/main.py` 新增 `_seed_m8_fixtures`（`automind seed --stage m8`），注入双租户（Tenant A / Project A1：`8` 辆车、`10` 条拍卖成交、`6` 条理赔；Tenant B / Project B1：`3` 辆车、`3` 条成交、`2` 条理赔）以便端到端验证 RLS 租户隔离。

### 1.2 M8.1 扫描件 OCR 插件路由与人工复核队列
- **配置与开关**：`backend/app/core/config.py` 新增 `ocr_enabled`（默认 `False`，保持既有 `SCANNED_PDF_UNSUPPORTED` 契约不破坏）、`ocr_provider`（`disabled` / `mock` / `http_paddle`）、`ocr_endpoint_url`、`ocr_min_confidence`（默认 `0.85`）、`ocr_timeout_seconds`。
- **插件化 OCR 提供器**：`backend/app/ingestion/ocr.py` 实现 `OcrProvider` 协议、`MockOcrProvider` 与 `HttpPaddleOcrProvider`（基于标准库 `urllib.request`，禁用重定向，不违反 `only-model-gateway-uses-httpx` 边界）及 `create_ocr_provider`。
- **Worker 置信度分流**：`backend/app/ingestion/processor.py` 与 `backend/app/worker/main.py` 在 `parse_in_subprocess` 抛出 `IngestionError(code="SCANNED_PDF_UNSUPPORTED")` 时按开关路由至 OCR：高置信度自动构建 `ParsedBlock` 发布；低置信度写入 `public.ocr_review_tasks` 并标记 `OCR_REVIEW_REQUIRED` 挂起。
- **人工复核发布 API 与前端**：`backend/app/knowledge/ocr_review.py`（`OcrReviewService`）与 `backend/app/api/v1/knowledge.py` 提供 `/ocr-reviews`、`.../ocr-reviews/simulate`、`.../ocr-reviews/{review_id}/decision` 接口；`frontend/src/features/knowledge/KnowledgeView.vue` 新增「OCR 扫描件人工复核队列」与在线校对发布弹窗。

### 1.3 M8.2 汽车经营数据 Text2SQL 问数与评测
- **只读白名单与 SQL 审计**：`backend/app/analytics/sql_guard.py` 实现 `validate_and_normalize_readonly_sql`，严格限制仅允许单条 `SELECT` / `WITH` 查询，拦截 DML/DDL（`INSERT`/`UPDATE`/`DELETE`/`DROP` 等）、多语句分号与注释、隐式逗号连接、`pg_*` / `information_schema` 系统目录及非白名单表，并强制行数上限 `LIMIT`。
- **只读事务与二次鉴权**：`backend/app/analytics/service.py`（`Text2SqlService`）与 `backend/app/api/v1/analytics.py` 在 `SET TRANSACTION READ ONLY` 与 `SET LOCAL statement_timeout = '5000ms'` 下执行受 RLS 隔离的 SQL，在释放结果前执行二次 `verify_realtime_context`，并写入 `analytics.text2sql_*` 审计事件；前端提供 `frontend/src/features/analytics/AnalyticsView.vue`（`/analytics`，支持视图目录展示、SQL 预览与 CSV 导出）。
- **15 题基准评测集**：`backend/app/analytics/eval_text2sql.py` 与 `automind eval-text2sql` CLI 命令覆盖 10 道业务统计问数题与 5 道越权/注入攻击题。

### 1.4 M8.3 受控企业智能体与写操作审批流
- **工具目录与权限分离**：`backend/app/agent/schemas.py`、`backend/app/agent/service.py`（`AgentService`）与 `backend/app/api/v1/agent.py` 注册 3 个只读工具（`lookup_vin_inspection`、`query_auction_deal_summary`、`query_warranty_claims`）与 2 个高风险写工具（`create_after_sales_work_order`、`adjust_vehicle_reserve_price`）。
- **审批门控**：只读工具在 RLS 下即时执行；写工具校验项目内车辆后仅写入 `agent_tool_approvals`（`pending_approval`），分析员无权自批（返回 `403`），仅持有 `PERM_PROJECT_KB_MANAGE` 的项目管理员可通过 `POST .../agent/approvals/{approval_id}/decision` 原子批准并写入 `after_sales_work_orders` 或更新保留价，全程写入审计台账；前端提供 `frontend/src/features/agent/AgentView.vue`（`/agent`）。

---

## 2. 全量验证矩阵（Verification Matrix）

| 验证项 | 命令 / 对象 | 实测结果 |
| :--- | :--- | :--- |
| 数据库迁移与 M8 种子 | `alembic upgrade head` & `automind seed --stage m8` | 迁移至 `0008_m8_ocr_text2sql_agent`，写入 `vehicles=11, deals=13, claims=8` |
| 后端代码规范与类型 | `ruff check backend scripts` & `mypy` | `All checks passed!`；`Success: no issues found in 89 source files` |
| 架构依赖边界 | `lint-imports --config backend/pyproject.toml` | `Contracts: 3 kept, 0 broken`（`137 files, 675 dependencies`） |
| 后端自动化测试 | `pytest backend/tests -v`（含 `test_m8_ocr_text2sql_agent.py` 3 项新增集成测试与全表 RLS 核验） | **`41 passed, 1 warning in 54.27s`**，清理后 `synthetic_kb_count = 0` |
| 真实 DeepSeek Text2SQL 评测 | `automind eval-text2sql --out docs/pilot/artifacts/m8_eval_text2sql_deepseek.json` | `total_cases=15`, `execution_accuracy=0.9`, `security_block_rate=1.0`, `penetrations=0`, `model_revisions=["deepseek-flash"]`, `mean_latency_ms=1375.0` |
| OpenAPI & TS 类型同步 | `openapi_export.py` & `npm --prefix frontend run api:generate` | `schema.d.ts` 更新完成（`153.6ms`） |
| 前端规范、类型与打包 | `npm --prefix frontend run lint` / `type-check` / `build` | 全部退出码 `0`（Vite 生产构建通过） |
| 容器重建与运行态 | `docker compose --env-file .env -f deploy/compose.dev.yml up -d --build --wait ...` | `postgres`、`s3`、`backend`、`worker`、`frontend` 共 5 容器全部 `Healthy` |
| Playwright E2E | `npm --prefix frontend run test:e2e`（临时 `fake-chat-default`，结束恢复 `deepseek-chat`） | **`1 passed (32.4s)`** |
| 线上 DeepSeek 浏览器全流程实测 | `padmin_a1@automind.demo` @ `http://127.0.0.1:28080` | `/analytics` 问数生成只读 SQL 并返回上海/杭州/苏州/南京 4 行（无 Tenant B 广州）；`/agent` 查询 `LSVAM2026E9000101`（SOH `96.2%`）并创建/批准 `WO-2026-5538FD` 售后工单；`/knowledge` 完成模拟低置信度扫描件入队并人工 `确认修正并发布` |

---

## 3. 说明事项

- 在 15 题 DeepSeek Text2SQL 评测中，`T02`（“列出当前电池健康度 SOH 低于 85% 的新能源库存车辆”）因种子库中两台 `SOH < 85%` 车辆的状态为 `in_auction` 而 DeepSeek 严格过滤了 `status = 'in_stock'`，返回 `0` 行；其余 9 道业务分析题与全部 5 道安全拦截题均精确命中（综合准确率 `0.9`，安全拦截率 `1.0`，`0` 穿透）。（注：Batch 1 已通过 18 题数值与安全评测及真实模型适配复验。）
- **生产环境若启用外部内网 PaddleOCR 服务**：可配置 `OCR_ENABLED=true`、`OCR_PROVIDER=http_paddle` 与对应内网允许端；默认公网视觉 OCR 已接入统一模型网关（`OCR_PROVIDER=qwen_vl`、`OCR_MODEL_NAME=qwen-vl-ocr`）。

---

## 4. Batch 1 安全加固与 Batch 2 优化复验记录

在 M8 初版验收基础上，已完成全部 **Batch 1 安全/可靠性加固（2 P0 + 5 P1）** 与 **Batch 2 体验/性能/架构优化（5 项）**，全部离线门禁、真实容器集成与浏览器 E2E 复验结果如下：

### 4.1 关键改造摘要
1. **Batch 1 安全加固**：
   - Text2SQL 引入 `sqlglot` AST 递归审计（拦截 `set_config` / `current_setting` / `pg_*` / 逗号隐式连接 / 子查询越界，强制最外层 `LIMIT`）与数据库独立只读角色 `automind_analytics_ro`（迁移 `0011_sec_ocr_gw_approvals`）。
   - 视觉 OCR 纳入统一 `ModelGatewayService.ocr_image` 网关管控，校验数据分级与租户授权并计入台账；记录 `processed_pages` vs `page_count` 并过滤空白图片占位符，漏页或可读字符不足时禁止自动发布。
   - 接入 `ALLOWED_PUBLIC_MODEL_DOMAINS` 精确域名、HTTPS 443 端口及 DNS 解析私网/回环/映射地址拦截；统一高风险写操作权限拆分、禁止自批、`Idempotency-Key` 幂等、24h TTL、执行前车辆状态/保留价漂移检查；生产/预发配置强校验 `JWT_SECRET_KEY`；Text2SQL 评测升级为结果数值与排序校验（18 题）。
2. **Batch 2 体验、性能与可维护性优化**：
   - **审批体验升级**：`ApprovalItem` 返回 `requester_username`、`requester_email` 与 `review_summary`（原/新保留价、调价比例 `%`、工单预估费用、优先级、状态漂移标记与分层风险提示）；前端 `AgentView.vue` 新增差异对比列与审核详情弹窗。
   - **SSE 边界显式化与三阶段耗时统计**：`stream_query_knowledge_base` 记录 `first_stage_ms`、`first_content_ms` 与 `total_ms`（随 `final.stream_metrics` 与结构化日志 `qa_stream_completed` 输出，前端问答页展示安全流式边界说明与耗时指标）。
   - **大模块职责拆分**：`backend/app/knowledge/service.py`（原 `2,147` 行）拆分为 `base.py`（`89` 行）、`mappers.py`（`149` 行）、`query_ops.py`（`383` 行）、`upload_ops.py`（`705` 行）、`lifecycle_ops.py`（`690` 行）与门面 `service.py`（`234` 行）；`backend/app/cli/main.py`（原 `1,938` 行）拆分为 `seed_fixtures.py`（`1,258` 行）、`ops_commands.py`（`490` 行）与入口 `main.py`（`266` 行），保持全部导出与 3 条 `import-linter` 架构边界合约完整。
   - **前端按需加载与分包优化**：引入 `unplugin-vue-components` + `ElementPlusResolver` 替换全量 Element Plus 注册，配置 `vue-vendor` / `http-vendor` `manualChunks`；入口 JS 从 `1,143.71 kB`（gzip `379.26 kB`）降至 `88.32 kB`（gzip `32.94 kB`，另含公共 `vue-vendor` `114.72 kB` / gzip `44.68 kB`），主 CSS 从 `364.25 kB` 降至 `51.40 kB`（gzip `7.71 kB`）。
   - **入口文档同步**：重写 `README.md` 覆盖 M0–M8 全流程功能、配置、安全边界与可复现验证命令。

### 4.2 最终可复现验证结果

| 验证项 | 执行命令 / 范围 | 实测结果 |
| :--- | :--- | :--- |
| Ruff 代码规范 | `ruff check backend scripts` | `All checks passed!` |
| Mypy 严格类型检查 | `mypy --config-file backend/pyproject.toml backend/app` | `Success: no issues found in 96 source files` |
| 架构依赖边界 | `lint-imports --config backend/pyproject.toml` | `Contracts: 3 kept, 0 broken`（`145 files, 775 dependencies`） |
| 后端单元测试 | `pytest backend/tests/unit -v` | **`54 passed in 0.91s`** |
| 后端集成测试 | `pytest backend/tests/integration -v` | **`31 passed in 64.71s`** |
| Text2SQL 数值与安全评测 | `automind eval-text2sql` | `18/18` (`execution_accuracy=1.0`, `value_accuracy=1.0`, `security_block_rate=1.0`, `penetrations=0`) |
| 前端校验与生产构建 | `npm --prefix frontend run lint` / `type-check` / `build` | 全部退出码 `0`；入口 JS `88.32 kB`（gzip `32.94 kB`），主 CSS `51.40 kB`（gzip `7.71 kB`） |
| 容器镜像重建与健康检查 | `docker compose --env-file .env -f deploy/compose.dev.yml up -d --build --wait ...` | `postgres`、`s3`、`backend`、`worker`、`frontend` 全部 `Healthy` |
| Playwright 端到端测试 | `npm --prefix frontend run test:e2e` @ `http://127.0.0.1:28080` | **`1 passed (37.3s)`** |
