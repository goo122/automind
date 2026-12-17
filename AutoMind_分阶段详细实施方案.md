# AutoMind 企业级汽车业务智能助手 · 分阶段详细实施方案

**配套基线** [AutoMind_技术设计方案_v1.0_最终版.md](./AutoMind_技术设计方案_v1.0_最终版.md)　｜　**编制日期** 2026-12-06

本方案为工程团队与 AI 编码代理提供从零搭建至试点放行的**分步骤执行手册**。遵循“先打通权限与存储硬边界，再接入模型与检索，最后完成前端交付与破坏性灾备演练”的严格顺序；**任一阶段未全部通过其 Definition of Done（DoD）门禁，禁止合并进入下一里程碑**。

---

## 1. 总体推进路线与日常工程流

### 1.1 里程碑依赖路线图

```mermaid
flowchart LR
    M0["M0 工程骨架与 S3/PG 底座"] --> M1["M1 身份解耦、强制 RLS 与立即撤权"]
    M1 --> M2["M2 版本化 S3、任务接管与原子发布/撤下"]
    M1 --> M3["M3 多模型、硬预算、混合检索与重建"]
    M2 --> M3
    M2 --> M4["M4 OpenAPI 客户端与 Vue 3 企业前端"]
    M3 --> M4
    M4 --> M5["M5 试点压测、升降级与 Stage 1 破坏性灾备"]
```

### 1.2 日常开发与 PR 合并标准流

每次代码变更均按以下固定顺序在本地与 CI 执行，防止契约漂移或边界破损：
1. **模型/Schema 变更** → 编写 Alembic 迁移脚本（普通表结构与 `CREATE INDEX CONCURRENTLY` 严格分文件）→ 空库 & 上一版快照双路径迁移测试。
2. **契约同步** → 导出最新 `openapi.json` → 运行前端生成脚本刷新 `frontend/src/api/generated/` → 校验无未提交差异。
3. **静态与架构护栏** → 运行 `ruff` / `mypy` / `eslint` / `vue-tsc` + `lint-imports`（检查跨模块依赖边界）。
4. **真实数据库与集成测试** → 针对本地容器 PostgreSQL + S3 运行 Pytest（含 `pg_tables` RLS 标志断言与真实运行角色行级测试）。
5. **RAG 变更专项（M3 起）** → 跑通 `automind eval --suite frozen` 输出与当前基线的 Recall@5 / 正确率 / 拒答率 Diff 报告。

---

## 2. M0 详细实施方案 · 工程骨架、S3 契约与 CI 底座

**阶段目标**：跑通开发环境冷/热启动、空库 Alembic 迁移、S3 版本化冒烟、`import-linter` 门禁与 `FakeProvider` 探针。

### 2.1 目标 Monorepo 目录结构

```text
AutoMind/
├── backend/
│   ├── app/
│   │   ├── api/v1/                 # 路由与请求/响应转换
│   │   ├── core/                   # config, db(ScopedUnitOfWork), security, logging
│   │   ├── identity/               # users, user_identities, auth_sessions, platform_roles
│   │   ├── access/                 # ProjectScope, RBAC 权限点, 成员管理
│   │   ├── knowledge/              # kb, documents, versions, builds, chunks, S3/Scanner 接口
│   │   ├── ingestion/              # DocumentParser, 子进程执行器, Worker 领取与发布
│   │   ├── retrieval/              # 汽车分词器, 双路召回, RRF, Rerank, 评测器
│   │   ├── qa/                     # 会话, Query Rewrite, Prompt 防护, 引用核验
│   │   ├── model_gateway/          # DeepSeek/Qwen/Ollama/OpenAI/Fake, 预算与槽位
│   │   ├── audit/                  # 双分支审计, 独立台账钩子
│   │   ├── ops/                    # purge_tasks 执行器, 健康探测, 指标
│   │   ├── worker/                 # 独立 Worker 入口与心跳协程
│   │   └── cli/                    # automind seed / bootstrap-admin / eval
│   ├── migrations/                 # Alembic 环境与版本脚本
│   ├── tests/                      # unit / integration(rls, s3, concurrency) / eval
│   └── pyproject.toml              # uv 锁依赖 + import-linter 配置
├── frontend/
│   ├── src/
│   │   ├── api/generated/          # OpenAPI 自动生成客户端（禁止手改）
│   │   ├── api/client.ts           # Axios 拦截器（串行刷新/CSRF/AbortController）
│   │   ├── stores/                 # Auth, Tenant/Project Scope（切换全清）
│   │   ├── features/               # auth, workspace, kb, documents, qa, admin, audit
│   │   └── router/
│   └── package.json
├── deploy/
│   ├── compose.dev.yml             # PG16+pgvector(命名卷) + 版本化 S3 + backend + worker + frontend
│   └── nginx/                      # 同源反向代理与 Cache-Control 规则
├── docs/                           # 00-architecture ~ 04-runbook + docs/adr/
├── scripts/                        # openapi_export.py, rls_audit.py, s3_smoke.py
└── .github/workflows/ci.yml
```

### 2.2 分步实施任务

| 步骤 | 具体实施动作 | 关键防坑要点 |
|---|---|---|
| **M0.1 工具链锁定** | 初始化 `pyproject.toml`（Python 3.12、`uv.lock`、FastAPI、SQLAlchemy 2 async、`asyncpg`、Alembic、`boto3`/`aioboto3`、`import-linter`）与前端（Node LTS、`pnpm`、Vue 3、Element Plus、Pinia、`@hey-api/openapi-ts`）。 | Windows D 盘直接开工即可；若感知绑定挂载慢，代码放 WSL2 Linux 目录；PG 数据卷始终用 Docker 命名卷。 |
| **M0.2 容器底座与 S3 选型** | 编写 `deploy/compose.dev.yml`，拉起 `pgvector/pgvector:pg16`（命名卷 `pg_data`）与**支持 S3 Object Versioning 的活跃兼容镜像**（如 RustFS、SeaweedFS 或 LocalStack S3；禁止未经登记使用已归档无维护的旧 MinIO 最新动态标签）。 | 创建初始化脚本：自动建私有桶并执行 `PutBucketVersioning(Status='Enabled')`；编写 `scripts/s3_smoke.py` 验证 `PutObject -> VersionId -> 覆写 v2 -> 按 VersionId 读取 v1 -> 按 VersionId 物理删除 v1 后不可读`。 |
| **M0.3 空壳服务与探针** | 实现 `backend`（`GET /health/live`、`GET /health/ready` 验证 DB 连接、Alembic 版本与 S3 桶连通）与 `worker` 最小存活心跳进程；配置结构化 JSON 日志与 `X-Request-ID` 中间件。 | 禁止日志打印环境变量与请求体；`health/ready` 失败返回 `503`。 |
| **M0.4 Alembic 模板** | 初始化 Alembic async 模板，验证空库 `alembic upgrade head` 与 `downgrade base`；新建一个含注释说明的非事务 `CONCURRENTLY` 索引脚本范例。 | 预先创建 `automind_migrator`、`automind_api`、`automind_worker` 三个数据库角色初始化 SQL，确保运行时账号无 `SUPERUSER` 与 `BYPASSRLS`。 |
| **M0.5 护栏与 CLI 入口** | 配置 `[tool.importlinter]` 契约并跑通空骨架检查；编写 `scripts/openapi_export.py` 与前端生成命令；搭建 `automind seed` CLI 框架与 `FakeProvider` 占位接口。 | M0 阶段 `automind seed` 仅需可执行入口和健康探针命令，业务种子随 M1–M3 逐阶段写入。 |

### 2.3 M0 验收门禁（DoD）

- [ ] `docker compose -f deploy/compose.dev.yml up -d --build` 成功启动且所有服务 `healthy`；**分别记录“首次冷构建耗时”与“镜像已缓存后启动耗时”**。
- [ ] `scripts/s3_smoke.py` 验证对象存储版本生成、精确版本读取与精确版本物理删除全部通过，并在 `docs/adr/001-s3-backend.md` 登记本地镜像来源、摘要与试点可选迁移路径。
- [ ] `lint-imports`、`ruff`、`mypy`、`alembic upgrade head`、`openapi` 客户端零差异检查与 `FakeProvider` 探针全绿。

---

## 3. M1 详细实施方案 · 身份解耦、强制 RLS 与立即撤权闭环

**阶段目标**：在不引入任何模型调用和文档解析前，100% 证明企业多租户/项目硬隔离、双范围审计与即时撤权边界。

### 3.1 分步实施任务

| 步骤 | 具体实施动作 | 关键防坑要点 |
|---|---|---|
| **M1.1 核心权限表迁移** | 创建 `users`、`user_identities`、`auth_sessions`、`platform_roles`、`tenants`、`tenant_memberships`、`projects`、`project_memberships`、三范围 `idempotency_records`、`audit_events`。 | 1. 补齐 `projects` `UNIQUE(tenant_id, id)` 与 `project_memberships` 连向 `tenant_memberships(tenant_id, user_id)` 的复合外键。<br>2. `idempotency_records` 拆平台级/租户级/项目级**三条局部唯一索引**，杜绝 `NULL` 列破坏唯一约束。 |
| **M1.2 `ScopedUnitOfWork`** | 在 `core/db.py` 实现作用域事务上下文管理器，任何仓储调用必须传入 `ScopedUnitOfWork`，事务首部执行 `set_config('app.user_id'|'app.tenant_id'|'app.project_id', ..., true)`。 | 禁止暴露全局裸 `AsyncSession` 给业务层；`is_local = true` 保证连接归还 `asyncpg` 连接池即刻失效上下文。 |
| **M1.3 双模板强制 RLS** | 为所有表启用 `ENABLE + FORCE ROW LEVEL SECURITY`。按 v1.0 §3.4 实现租户级策略、项目级单条策略（`scope AND owner` 合一）与 `audit_events` 双分支策略；为全局身份表配置最小专用查找函数/通道。 | **严禁把同一角色的 `scope` 与 `owner_user_id` 拆成两条 `PERMISSIVE` 策略**（PostgreSQL 默认按 OR 合并会造成越权漏洞）。必要时显式叠加 `AS RESTRICTIVE`。 |
| **M1.4 受限函数骨架** | 创建 `app_lookup_identity_for_login`、`app_get_tenant_usage_summary`、`app_execute_purge_batch` 占位结构，声明函数拥有者列权限与适配 `FORCE RLS` 的策略。 | 全部使用 `SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp`，显式限定表名，同事务 `REVOKE ALL ... FROM PUBLIC` 后精准授权。 |
| **M1.5 认证与防爆破** | 实现 Argon2id 密码校验、限速与 `ACCOUNT_LOCKED`、15 分钟 `kid` JWT、7 天 HttpOnly 轮转 Refresh Cookie + 复用检测吊销全族 + Origin/CSRF 校验、`POST /auth/password`。 | 每次请求在 DB 事务内核验：会话未撤销 + `users.status='active'` + `tenant_memberships` 有效 + `project_memberships` 有效。 |
| **M1.6 成员与护航 API** | 实现平台建用户/租户接口、租户/项目成员 `GET/PUT/DELETE`（含 `If-Match`/`If-None-Match: *`）与 `GET T/audit-events`、`GET P/audit-events`。 | 锁 `tenants` 行串行检查，**禁止移除/降级最后一名有效 `tenant_owner`**；租户接口只允许改 `tenant_memberships`，绝不触碰 `users.status`。 |
| **M1.7 M1 种子与测试夹具** | 扩展 `automind seed --stage m1`：生成 2 租户（车企 A/B）、4 项目、平台管理员、各租户 owner/admin 及同项目 2 名分析员、操作员、审计员。 | 固定随机种子和确定 UUID，方便集成测试直接引用。 |

### 3.2 M1 强制验证测试（全部用真实运行角色 `automind_api` 运行）

- [ ] **全库 RLS 覆盖率测试**：查询 `pg_class` 断言白名单外全部表均开启 `relrowsecurity = true AND relforcerowsecurity = true`。
- [ ] **真实角色行级测试**：分别用空上下文、无项目身份的租户管理员、项目 1 分析员、项目 2 分析员执行直接 SQL/API 验证可见行与可写行：租户管理员可查 `GET T/audit-events` 但无法读取项目成员业务表；跨租户/跨项目返回 `404`。
- [ ] **立即撤权闭环**：登录 → 获取项目授权 → 管理员 `DELETE P/members/{user_id}` 或 `DELETE T/members/{user_id}` → 原用户携带未过期 Access Token 再次请求立即返回 `403/404`；刷新令牌复用立即吊销全会话族。

---

## 4. M2 详细实施方案 · 版本化 S3、任务接管与原子发布/撤下

**阶段目标**：跑通文档流式上传、恶意检测隔离、独立可终止子进程表格解析、合并原子认领、乱序发布一致性与按 `storage_version_id` 精确物理删除。

### 4.1 分步实施任务

| 步骤 | 具体实施动作 | 关键防坑要点 |
|---|---|---|
| **M2.1 知识库与版本表迁移** | 创建 `embedding_spaces`、`knowledge_bases`、`index_generations`、`documents`、`document_versions`、`document_builds`、`document_chunks`、`document_processing_jobs`、`purge_tasks`。 | 1. 补齐 `document_versions` 候选键 `UNIQUE(scope, document_id, id)` 与 `index_generations` `UNIQUE(scope, kb_id, id)`。<br>2. 双向发布指针设 `DEFERRABLE INITIALLY DEFERRED`。<br>3. `display_name`、`category`、`tags`、`effective_from`/`to` 全部存在 `document_versions` 上。 |
| **M2.2 S3 与恶意扫描适配** | 实现 `S3ObjectStorage`（写返回 `(storage_key, storage_version_id, checksum_sha256)`，读/删显式传 `storage_version_id`）与 `MalwareScanner`（`NoopScanner` 仅开发可用，启动校验生产禁用）。 | 同步校验：20 MiB 上限、魔数与容器膨胀比、合法编码、`effective_from <= effective_to`（违者 422）。幂等指纹包含规范化 `tags` 及全量元数据。 |
| **M2.3 认领与清理函数** | 实现 `app_claim_next_job`：单 SQL 原子扫描到期 `queued` 与租约过期 `running`，超 `max_attempts` 转终态 `failed`，否则递增 `attempts` 与 `lease_epoch`、设 90s 租约。实现 `app_execute_purge_batch`。 | 声明拥有角色列权限以兼容 `FORCE RLS`；`Worker` 所有分批写 `document_chunks` 与发布事务必须用 WHERE/条件检查 `(job_id, lease_epoch, tenant_id, project_id)` 与有效租约。 |
| **M2.4 Worker 与子进程隔离** | 构建 Worker 主循环（每 30s 独立协程续约）与可强制终止的独立解析子进程执行器（设置 OS 内存与硬超时阈值，例如 `RLIMIT_AS` / 子进程超时 `SIGKILL`）。 | 解析与模型出站严格在 DB 事务外；超时直接杀子进程释放内存，写入任务 `error_code = 'PARSE_TIMEOUT'`，**不影响此前上传已返回的 202**。 |
| **M2.5 汽车表格解析与扫描检** | 实现 `PdfParser`（如基于 `pymupdf` + `pdfplumber`/表格提取）、`DocxParser`、`TextParser`、`MarkdownParser`。将跨页/长表格转 Markdown 并拼接表头与 `section_path`；逐页核查有效文本密度。 | 单元测试必须覆盖三类样本：**单页纯图片 PDF、短文本精密表格（不能误杀）、混合图文扫描 PDF**；扫描不可提取写 `error_code = 'SCANNED_PDF_UNSUPPORTED'`。 |
| **M2.6 原子发布与锁序重跑** | 实现发布服务：仅面向活动 `generation`；按唯一锁序（同表按 `id` 升序）核验状态、切换 `is_selected` 与 `documents.published_version_id`。封装 `40P01`/`40001` 事务有界重跑装饰器。 | v2 失败保持 `published_version_id = v1`；重跑仅重跑本地 DB 事务，严禁重发外呼。 |
| **M2.7 撤下与版本化擦除** | 实现 `DELETE D`（立即 tombstone + 取消非终态任务 + 写立即可运行清理任务）；实现 `purge_tasks` 执行器按 `(storage_key, storage_version_id)` 物理擦除切片与 S3 版本；实现 `GET D/versions/{version_id}/chunks/{chunk_id}` 30 天历史回看与超期/撤下 404。 | 清理重跑必须完全幂等；对已撤下文件清理验证需直连 S3 检查指定 `VersionId` 物理不存在（不可仅看 HTTP GET 404）。 |
| **M2.8 M2 种子扩展** | 扩展 `automind seed --stage m2`：使用固定向量桩自动导入 5 类模拟汽车业务文档（含跨页过户材料表、车型料号、同名但规则相反的双租户交割手册）。 | 为 M3 检索与 M4 演示备齐真实可切片语料。 |

### 4.2 M2 强制破坏性验收清单

- [ ] **乱序并发**：同文档连续上传 v2（人为延迟）与 v3（立即完成），验证 v3 发布后晚到的 v2 自动转为 `cancelled`，绝不回退覆盖 v3。
- [ ] **崩溃接管**：Worker A 认领后 `kill -9` 模拟崩溃，租约到期后 Worker B 原子认领过期 `running`（`epoch+1`）；恢复模拟迟到 Worker A 提交写入，验证被数据库条件 100% 拒绝。
- [ ] **子进程与扫描件**：上传超大恶意超时样本验证子进程被强杀且 Worker 存活继续续约其它任务；上传纯图片扫描 PDF 验证上传返回 202 后任务稳定落入 `failed`（`SCANNED_PDF_UNSUPPORTED`）。
- [ ] **版本化物理删除**：撤下文档并执行清理后，直连 S3 验证对应 `VersionId` 已被永久物理移除，重复执行清理任务幂等成功。

---

## 5. M3 详细实施方案 · 多模型、硬预算、混合检索与跨维度重建

**阶段目标**：打通四类模型与 `FakeProvider`、短事务硬预算并发防超发、汽车双写混合检索、Prompt Injection 防护及跨维度代次重建。

### 5.1 分步实施任务

| 步骤 | 具体实施动作 | 关键防坑要点 |
|---|---|---|
| **M3.1 模型与预算表迁移** | 创建 `model_profiles`、`tenant_model_grants`、`project_ai_settings`、`tenant_daily_budgets`、`model_call_records`、`usage_ledger_events`、`concurrency_slots`。 | `model_call_records` 按 `(tenant_id, project_id, request_id, call_seq)` 唯一；`usage_ledger_events` 按 `(call_record_id, event_seq)` 唯一。 |
| **M3.2 网关与外发策略** | 实现 `DeepSeek`、`Qwen`、`Ollama`、`OpenAI` 兼容适配器及 `FakeProvider`（支持正常/慢/超时/限流/伪造引用注入模拟）。关闭 HTTP 自动重定向，校验内网精确白名单。 | 上传向量化、查询向量化、重排、聊天（含改写）四处调用全部统一进 `model_gateway` 校验租户许可与数据分类。 |
| **M3.3 硬预算与并发槽位** | 实现短事务预算预留器：外呼前预留输入+最大输出费用/token 上界，事务外执行调用，返回后按 `(request_id, call_seq)` 幂等结算退余；Worker 导入按整批切片合并预留。实现 `concurrency_slots` 租约分配器。 | 无法估算上界的端点禁止开启硬预算模式；`unknown` 状态保留预留等待对账；重复回调绝不重复扣款。 |
| **M3.4 汽车分词与跨维度索引** | 实现版本化汽车词典分词器 + 正则双写保护（`AM-X7`/`2026款`/VIN）+ 停用词过滤；使用独立非事务 Alembic 迁移为实验空间创建部分表达式索引（1024/1536 用 `vector` HNSW；3072 用 `halfvec` 索引+原向量复排或精确扫描），检查 `indisvalid`。 | **必须用实际 `asyncpg` 预编译语句与窄项目分布跑 `EXPLAIN (ANALYZE, BUFFERS)`**，对比精确扫描召回和 P95；索引未就绪禁止启用对应 profile。 |
| **M3.5 双路检索与元数据头** | 实现词项 Top 20（`ts_rank_cd`）+ 向量 Top 20 + RRF（`k=60`）+ 可选 Reranker（异常降级 RRF 写 `degraded_mode`）；过滤 `published_version` 快照中的 `category`/`tags`/`effective_from`/`to`；拼装完整证据头。 | 严格只读 `documents.published_version_id` 与 `kb.active_generation_id` 选中的 `is_selected = true` build。 |
| **M3.6 改写、注入防护与鉴权** | 实现可控轻量 Query Rewrite（取最近 1–2 轮未撤下历史并写 `rewrite_dependency_message_ids`，撤下/过期沿依赖传播失效）；实现 `<untrusted_evidence>` 隔离与结构化输出白名单核验；落实调用前与落库前二次鉴权（版本变重取 1 次，冲突 `409 SOURCE_CHANGED`）。 | **调优监控日志只记版本号、耗时、结果码与 `request_id`，严禁留存原问题或改写后文本**。 |
| **M3.7 影子代次重建** | 实现 `POST K/index-rebuilds`：锁外构建影子 `build`（绝不触碰 `documents.published_version_id`），锁内按照全局锁序与 ID 排序核对存量与增量差异、补建后再一次切换 `active_generation_id`；支持同方式完整核对后一键回切。 | 测试重建中途并发上传 v3 与撤下另一份文档，回切后 v3 可查、已撤下不可见。 |
| **M3.8 评测集与 M3 种子** | 扩展 `automind seed --stage m3` 注入 ≥50 题冻结评测集（40+ 可答题含跨页表/车型编号/多轮追问/版本更新 + 10+ 无答案及冲突题 + 注入攻击样本）；实现 `automind eval` 离线跑分对比工具。 | 严禁调参集与冻结验收集交叉污染。 |

### 5.2 M3 强制验收清单

- [ ] **并发预算竞争**：两副本并发请求抢占最后一笔每日预算，验证仅有 1 笔获批、另 1 笔返回 `429`；模拟超时、崩溃与重复回调验证扣款唯一且可对账释放。
- [ ] **跨维度重建验证**：从 1024 维模型影子重建至 1536 维（及验证 3072 维 `halfvec` 路径或精确路径）并执行一次回切，中途并发增删文档无丢失、无脏读。
- [ ] **离线指标达标（接入真实/试点评测模型）**：50 题冻结集 `Recall@5 ≥ 0.80`、要点正确率 `≥ 80%`、拒答率 `≥ 90%`、Prompt Injection 0 穿透、日志脱敏扫描零正文泄露。

---

## 6. M4 详细实施方案 · OpenAPI 客户端与企业级 Vue 3 前端

**阶段目标**：完成零手写契约漂移的企业级 Vue 3 界面，在浏览器内跑通完整汽车知识库上传、版本切换、问答溯源与撤权遮蔽剧本。

### 6.1 分步实施任务

| 步骤 | 具体实施动作 | 关键防坑要点 |
|---|---|---|
| **M4.1 契约生成与网络层** | 自动生成 `frontend/src/api/generated/`；配置 Axios：内存中注入 Access Token、单并发 Promise 锁串行刷新 Refresh Cookie、写操作附加 `X-CSRF-Token`、自动附带 `Idempotency-Key`（问答/创建）与 `If-Match`（修改/删除）。 | 请求拦截器打标发起时的 `(tenantId, projectId)`，响应回来发现当前上下文已切换立即丢弃；切换项目/登出调用 `AbortController.abort()` 并清空所有 Pinia Store。 |
| **M4.2 认证与工作台路由** | 实现登录页（含锁定倒计时展示）、租户/项目选择与顶部切换器、权限驱动菜单与路由守卫、工作台概览（展示项目当前 AI 配置与知识库概览）。 | 受保护页面禁用浏览器缓存，退出后浏览器“后退”不展示旧敏感视图。 |
| **M4.3 知识库与版本管理页** | 实现知识库创建（选定空间）、文档列表（支持按分类/标签/生效期过滤）、上传抽屉（Metadata 表单 + 进度）。列表严格拆分展示**“线上可问答版本（published）”**与**“最新上传/处理状态（desired + job error_code）”**；提供手动重试与二次确认撤下按钮。 | 上传异步解析失败（如 `SCANNED_PDF_UNSUPPORTED`）在任务状态栏以业务可读语言引导更换可提取文本 PDF，不破坏正在服役的 v1。 |
| **M4.4 问答工作区与溯源抽屉** | 实现私有会话侧边栏、提问框（1–2000 字校验 + 防连点）、阶段等待骨架屏（应对 12–25s 响应）、`degraded_mode` 降级提示横幅、引用点击弹出原文切片抽屉（展示 `version_no`、表格渲染、页码与“历史版本”徽章）。 | 若后端返回 `status: "source_withdrawn"`，整条气泡仅展示“该回答引用的业务制度已被管理员撤下，内容已隐藏”，不渲染残余文本。 |
| **M4.5 管理与双分支审计页** | 实现租户成员页、项目成员页、项目 AI 设置页（修改前弹出处理地域与能力提示）、租户审计与项目审计页。 | 严禁出现修改他人全局账号停用的误导入口；所有写操作携带当前整数 `revision`（`412` 冲突时提示刷新最新状态）。 |
| **M4.6 端到端与合规检查** | 编写 Playwright 自动化脚本，并增加针对幂等重放响应与网络抓取的断言测试。 | （预留 Stage 2 SSE 组件槽位：确保问答消息展示区按 `status -> final` 状态机解耦渲染，核验前不渲染业务正文）。 |

### 6.2 M4 强制验收清单

- [ ] **CI 契约门禁**：`openapi.json` 重新生成 TS 客户端 `git diff` 为空；无 TypeScript `any` 绕过契约类型。
- [ ] **Playwright 全剧本通过**：在浏览器内完整走通“A 操作员上传 v1 → A 分析员问答并点开表格引用 → 上传 v2 更改内容且故意使某次 v3 扫描件失败（v2 依然可查）→ B 租户同名文档隔离 → A 管理员撤下文档后旧问答遮蔽且追问不泄密 → 移除 A 分析员后立即踢出失效”。
- [ ] **无障碍与缓存验证**：核心表单与弹窗支持键盘 Tab/Enter/Esc 操作，所有受保护接口带 `Cache-Control: no-store`。

---

## 7. M5 详细实施方案 · 试点压测、升级回退与 Stage 1 破坏性灾备

**阶段目标**：用实测数据代替设计估计值，完成并发容量测试、升级回退演练与含独立台账缺口的破坏性恢复演练，提交企业准入签署包。

### 7.1 分步实施任务

| 步骤 | 具体实施动作 | 产出物与检验点 |
|---|---|---|
| **M5.1 试点生产化编排** | 编写试点部署配置：同源 TLS Nginx/Caddy、2 个 `backend` 副本、独立 `worker` 进程、PG WAL 连续归档开启、带版本控制与支持负责人的 S3 引擎、受控出站代理、Prometheus + 告警规则（不含高基数 `tenant_id` 标签）。 | 验证 4 项核心告警规则（可用性 5 分钟失败率、问答 P95/分阶段耗时、任务积压 >10 分钟、越权/外发阻断告警）均可真实触发并送达值班群/人。 |
| **M5.2 试点基线压测** | 利用压测脚本填充 **2 租户、4 项目、10 万切片**，启动 **20 在线并发虚拟用户 + 2 导入 Worker**（70% 列表详情读 + 30% 问答，后台持续导入文档）。预热 5 分钟、持续计量 30 分钟。 | 分别跑“固定延迟 `FakeProvider`（剥离外部抖动测本地底座开销）”与“真实试点模型端点”两轮；实测记录吞吐 RPS、端到端 P95、DB 连接池等待、硬预算锁耗时及每百问 token/费用。 |
| **M5.3 零停机升级回退** | 在 Staging 环境保留上一版本快照运行流量，执行 Expand 迁移 + 新版本滚动升级；随后模拟异常回滚至旧版镜像，验证读写兼容性。 | 证明观察窗内无需立即收缩旧列即可安全回滚。 |
| **M5.4 Stage 1 破坏性恢复演练** | 在独立隔离环境执行完整 4 步演练：<br>1. 做完基础备份与记录点后，**故意撤权 1 名成员、撤下 1 份手册、再人为丢弃独立安全台账的最后 1 条记录**；<br>2. 触发恢复，校验 PG WAL 与 S3 版本 SHA-256；<br>3. 清空全量 `auth_sessions` 强制重登；重放可见台账后发现尾部序号缺口，**系统保持受影响项目冻结拒绝放行**；<br>4. 由运维按操作手册向身份源与业务负责人核对重建缺失的撤权/删除名单并执行后解冻；<br>5. 演练人员用被撤权账号重登验证失权、用合法账号验证已撤下手册不可见。 | 归档真实计时：**实际 RPO（目标 ≤15m）、实际 RTO（目标 ≤4h）**、台账责任人签字、每一步截图/日志凭证。 |
| **M5.5 交接与准入签署** | 整理交付物清单：版本清单、镜像摘要、50 题实测报告、压测报告、恢复演练报告、故障处理 Runbook、值班联系表与已知问题清单。 | 业务、安全、运维三方完成**真实企业数据准入确认单**签署（含对实测性能与风险的接受签字）。 |

### 7.2 M5 试点放行硬门槛汇总表

| 验收项目 | 目标基线 | 实测填写栏（M5 完成后填入） | 是否放行 |
|---|---|---|---|
| 在线有效问答可用率 | ≥ 99.5% | `____ %` | `[ ]` |
| 普通列表 / 问答端到端 P95 | ≤ 500 ms / ≤ 12 s | `____ ms / ____ s` | `[ ]` |
| 10 万切片 50 题冻结集 Recall@5 / 正确率 / 拒答率 | ≥ 0.80 / ≥ 80% / ≥ 90% | `____ / ____% / ____%` | `[ ]` |
| 跨租户/跨项目/撤权越权泄露 | 0 次 | `____ 次` | `[ ]` |
| Stage 1 破坏性演练实测 RPO / RTO | ≤ 15 min / ≤ 4 h | `____ min / ____ h` | `[ ]` |

---

## 8. Stage 2 与二期独立扩展衔接清单

完成 M5 试点放行并稳定运行后，若企业提出更高 SLA 或新业务诉求，按以下条件单独开启后续立项，严禁与首期混合交付：

1. **Stage 2 生产增强项**
   - **SSE 安全流式**：在 M4 预留的状态机上开启“核验前仅推 `status` 进度、核验及二次鉴权通过后推文本”的安全流式输出。
   - **自动化灾备复制**：引入跨故障域单调序号撤权 Outbox 异步复制，替代 Stage 1 人工尾部核对流程。
   - **无网解析沙箱集群 & 企业基础设施联动**：将解析子进程升级为 `network_mode: none` 独立容器集群，对接企业 OIDC/企微/飞书/AD 与 ClamAV/KMS。
2. **二期业务扩展项（各自独立验收）**
   - **OCR 票据与扫描件识别**：利用已接通的 `DocumentParser` 路由接口接入 PaddleOCR，需先行准备脱敏汽车票据金标准集与人工低置信度复核界面。
   - **Text2SQL 经营分析**：复用 `conversations(session_type='text2sql')` 与 `ScopedUnitOfWork`，必须配套独立只读视图、SQL AST 白名单校验器与结果集核验评测集。
   - **Agent 多工具工作流**：复用 `model_gateway`、`model_call_records` 与权限上下文，必须建立工具权限传递契约与有副作用操作的人工二次确认流。
