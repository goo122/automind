# AutoMind 企业级汽车业务智能助手 · 技术设计方案 v0.4

**修订日期** 2026-12-06　｜　**基线状态** 工程实施就绪基线（Executable Baseline）　｜　**前版** v0.3（[AutoMind_技术设计方案_v0.3.md](./AutoMind_技术设计方案_v0.3.md)）

AutoMind 面向汽车业务团队交付一套按租户与项目严格隔离的企业级知识库问答系统。首期聚焦“文档上传与版本发布 → 混合检索与带证据问答 → 撤权即时生效与审计追溯”完整闭环，延续完全模拟汽车业务资料、Windows 11（WSL2）+ Docker Desktop、Vue 3 + TypeScript + Element Plus、FastAPI、PostgreSQL + pgvector 与 MinIO（S3 兼容）对象存储技术栈，统一支持 DeepSeek、Qwen、Ollama 及 OpenAI 兼容 API。

为防止首期过度设计导致进度失控，本版明确区分两阶段交付边界：
- **Stage 1（首期试点基线）**：覆盖多租户/项目硬隔离、强制 RLS、不可变版本与原子发布、汽车文档结构化解析、中文混合检索与 Prompt Injection 纵深防护、非流式问答、去热点用量记账、MinIO 统一存储、WAL 时间点恢复与自动化验收。
- **Stage 2（企业生产高可用与合规增强）**：覆盖跨故障域单调序号撤权 Outbox 自动回放、独立无网络命名空间解析器容器集群、SSE 分阶段流式输出与多轮指代消解增强、企业 IdP（OIDC/企微/飞书/钉钉/AD）与 KMS/ClamAV 生产联动。
- **二期独立扩展项**：OCR、Text2SQL、Agent 各自另行立项与单独验收，首期仅保留零成本接口扩展位，不与试点可靠性争夺交付窗口。

---

## 1. v0.3 → v0.4 审查修订索引

| 优先级 | v0.3 不足与隐患 | 对企业落地与维护的影响 | v0.4 修订落点与验收入口 |
|---|---|---|---|
| 阻断开发 | §3/§7 缺少账号创建与初始化规范，未隔离“租户移除成员”与“全局停用用户”，`users` 强耦合邮箱密码 | 跨租户用户在 A 租户离职可能误封其在 B 租户权限；后续接入企微/钉钉/OIDC 需大改用户表 | §3–4 拆分 `user_identities`，明确租户管理员不可改全局 `users.status`，补齐用户引导接口/CLI 与 JWT `kid` 轮换 |
| 阻断开发 | §6 仅一句“文档只作为证据”，§10 删去了 v0.2 的 Prompt Injection 验收 | 汽车外部手册或恶意上传文件内嵌间接注入指令时，可能诱导模型泄露提示词或伪造引用 | §6 恢复并强化不可信内容隔离、输出校验与白名单核对；§10 恢复 Prompt Injection 专项回归测试 |
| 阻断开发 | §3 全业务表强制 RLS 却只给队列建了函数，未覆盖后台清理、租户级审计及 `asyncpg` 隐式事务污染 | `purge_tasks`/过期清理无通道可执行，租户级审计缺失 `project_id` 报错，连接池复用存在串租户风险 | §3 区分租户级与项目级两套 RLS 模板，定义受限低权清理通道，强制 `ScopedUnitOfWork` 显式事务与 `is_local=true` |
| 阻断开发 | §4 存在双向外键且未规定全局写锁序；§5.6“历史版本可回看”与 §7“过期或已撤下 404”存在边界模糊 | 并发发布、撤下与重建极易触发 PostgreSQL `40P01` 死锁；前端回看历史版本行为不明确 | §4 规定 `DEFERRABLE` 约束与全局唯一锁序；§5.6/§7 明确“保留期内已替换版本可授权回看，超期与已撤下返回 404” |
| 架构演进 | §4 将 `document_chunks.embedding` 锁死为固定部署维度 `vector(D)` | 从本地 Ollama（768/1024 维）切换至云端 1536/3072 维模型时被迫全表 DDL 重建停机 | §4 改用无锁死维度的 `vector` 列 + `embedding_dimension` + Partial Expression HNSW Index，支持跨维度零停机切换 |
| 性能稳定性 | §8 要求每次外呼前事务性预留并回填租户预算 | 高并发问答与批量导入同时争抢同一行租户余额锁，造成严重行锁等待并击穿 P95 延迟 | §8 改为 Advisory Lock/信号量控制并发 + 追加写 `usage_ledger` 软硬阈值统计，消除单行热点锁 |
| 业务实效 | §5–6 未解决汽车手册核心的跨页表格、扫描件 PDF、地区/车型元数据与多轮指代，且 12s 非流式等待体差 | 金额/料号/过户清单被拆碎引发幻觉；扫描件静默产空切片；追问拒答导致业务方验收不通过 | §5 增加表格转 Markdown、章节路径保留与扫描件密度拦截；§6 预留业务元数据、轻量 Query Rewrite 及 v1.1 SSE 协议 |
| 环境一致性 | §9 开发用本地挂载卷、试点再换版本化对象存储，且遗漏 v0.2 的 WSL2 文件系统提醒 | 本地与试点走两套存储逻辑，撤权清理/孤儿对账在测试环境失效；Windows NTFS 挂载慢数倍 | §5/§9 Compose 内置 MinIO，开发与生产统一唯一 `ObjectStorage`（S3）；§9 恢复 WSL2 存储路径强制规范 |
| 范围控制 | §9 将跨故障域单调序号撤权 Outbox 复制直接列为首期基线，维护成本过高 | 自建跨区异步复制系统拖垮首期工期，且与本地快速迭代相悖 | §9 划分为 Stage 1（PITR + 强制全量会话失效 + 核对冻结）与 Stage 2（跨故障域 Outbox），确保先可靠上线 |
| 长期维护 | 缺模块依赖门禁、全库 RLS 覆盖率自动化校验、Prompt 资产版本化及一键本地仿真 | 长期迭代后模块越界引用、新增表漏配 RLS、改 Prompt 无客观对比基线 | §2/§11 引入 `import-linter`、`pg_tables` RLS 自动断言、配置哈希版本化、`FakeProvider` 与 `automind seed --demo` |

---

## 2. 系统架构、目录边界与长期维护护栏

### 2.1 运行拓扑与模块分层

采用**前后端分离 + 模块化单体（Modular Monolith）**，API 与 Worker 共享同一版本化后端镜像，以独立进程部署。首期所有异步任务与定时清理状态统一持久化在 PostgreSQL 中，文件统一读写 S3 兼容对象存储（开发与首期试点均为 MinIO），不提前引入 Redis 或独立向量库。

```mermaid
flowchart TB
    User["业务用户与管理员浏览器"] --> Proxy["同源 TLS 反向代理 (Nginx/Caddy)"]
    Proxy -->|"静态资源"| Web["Vue 3 + TypeScript + Element Plus (OpenAPI Client)"]
    Proxy -->|"/api/v1/*"| API["FastAPI API 进程 (ScopedUnitOfWork + Auth/RLS)"]
    API -->|"入队与读写"| PG["PostgreSQL + pgvector (强制 RLS + GIN + HNSW)"]
    API -->|"流式隔离上传/读取"| S3["MinIO / S3 兼容对象存储 (版本化私有桶)"]
    API -->|"受控出站/外发策略"| GW["Model Gateway (DeepSeek / Qwen / Ollama / OpenAI / Fake)"]
    Worker["独立 Worker 进程 (SKIP LOCKED + ProcessPool 解析)"] -->|"领取任务/写切片"| PG
    Worker -->|"拉取原件/清理孤儿"| S3
    Worker -->|"受控向量化出站"| GW
```

### 2.2 模块职责与允许依赖矩阵

| 模块与建议目录 | 拥有的数据、契约与核心职责 | 允许的依赖 |
|---|---|---|
| `backend/app/identity`、`access` | 账户、外部身份绑定、会话族、平台角色、租户/项目成员关系及动作授权判定 | Repository、时钟、密钥与密码接口 |
| `backend/app/knowledge`、`ingestion` | 知识库、文档元数据、不可变版本、构建批次、文档/清理任务、切片读取与对象存储适配器 | `access`、对象存储、`MalwareScanner`、`DocumentParser`、`model_gateway` |
| `backend/app/retrieval`、`qa` | 分词预处理、混合检索、RRF 融合、轻量 Query Rewrite、引用核验、会话与消息管理 | `knowledge` 只读查询接口、`access`、`model_gateway` |
| `backend/app/model_gateway` | 供应商适配器、能力目录、四处外发许可校验、并发信号量与 `usage_ledger` 记账 | 凭证解析器、受控 HTTP 客户端 |
| `backend/app/audit`、`ops` | 追加式审计事件、数据清理对账、结构化日志、Prometheus 指标与故障核对工具 | 由应用服务传入脱敏事件、受限清理通道 |
| `backend/app/api/v1`、`worker` | 路由校验、DTO 翻译、认领任务、开启 `ScopedUnitOfWork` 事务、调用应用服务 | 不得直接拼写业务 SQL 或调用供应商 SDK |
| `frontend/src/features`、`api/generated` | 页面组件、Pinia 作用域状态、表单校验；TypeScript 类型与客户端全自动生成 | 仅通过统一 Axios/OpenAPI 客户端访问服务端 |

### 2.3 长期维护的四道自动化护栏（CI 门禁）

为保证项目在多人协作与长期迭代中不腐化，以下四项规则全部纳入 CI 阻断检查：
1. **后端模块边界门禁（`import-linter`）**：配置架构契约，禁止 `qa`/`retrieval` 直接导入 `knowledge`/`ingestion` 的 ORM 模型或内部 Repository；禁止任何业务模块绕过 `model_gateway` 直接导入 `openai`/`httpx` 请求模型供应商；禁止 `api/v1` 越过 `service` 直接操作数据库会话。
2. **数据库 RLS 全覆盖自动断言**：Pytest 集成测试启动真实 PostgreSQL 实例后，查询系统视图 `pg_class` / `pg_tables`，强制校验除显式白名单表（如 `alembic_version`、平台级静态字典表 `model_profiles`）外，**所有业务表必须同时满足 `relrowsecurity = true` 且 `relforcerowsecurity = true`**。未来任何新功能加表漏配 RLS，CI 直接失败。
3. **前后端契约零漂移**：由 FastAPI Pydantic 模型导出 `openapi.json`，在 CI 中执行 `openapi-ts` 生成前端类型与请求客户端，并校验 `git diff --exit-code`；任何后端字段或枚举变更未同步更新前端生成产物即拦截合并。
4. **文档模块化演进约定**：在仓库内逐步维护 `docs/` 工程子文档与 `docs/adr/` 架构决策记录（建议结构：`00-architecture.md` 架构总纲、`01-schema-and-rls.md` 表结构与锁序、`02-api-contract.md` 契约与错误码、`03-rag-and-eval.md` 解析/分词/Prompt 版本、`04-runbook.md` 运维与恢复手册），确保设计变更、迁移脚本与回归评测同批提交。

---

## 3. 身份认证、权限矩阵与纵深隔离边界

### 3.1 账户、外部身份源与作用域隔离红线

- **用户与身份源解耦**：拆分全局账户表 `users` 与身份凭证绑定表 `user_identities(user_id, provider, issuer, subject, password_hash, ...)`。首期默认使用 `provider = 'local'`（邮箱 + Argon2id 密码）；Stage 2 接入企业 OIDC / 企微 / 飞书 / 钉钉 / AD 时，仅需新增身份映射记录，无需重构业务外键与权限体系。
- **跨租户身份红线**：一个自然人账户（`users.id`）可同时属于多个租户。**租户所有者或租户管理员只能管理本租户内的 `tenant_memberships.role` 与 `tenant_memberships.status`（如禁用或移除），绝对禁止修改全局 `users.status`**。全局账号冻结或离职全网封禁仅由 `platform_admin` 或企业统一 IdP 同步机制执行。
- **首期引导与账号管理**：首期支持通过受审计的平台引导 CLI（`automind bootstrap-admin` / `automind seed --demo`）及平台级/租户级用户创建接口初始化账号与租户；普通业务 API 严禁自行提升 `platform_admin` 权限。

### 3.2 细粒度权限矩阵

系统按**操作上下文 + 权限点（Permission）**判定访问权，禁止仅靠硬编码角色字符串放行。

| 动作与能力 | 允许主体 | 附加约束与前置核验 |
|---|---|---|
| 平台级用户创建、全局启停、模型目录配置与探针测试 | `platform_admin` | 仅可操作平台配置与健康探针；探测仅用固定合成文本；**无隐式读取任何租户业务正文权限** |
| 创建项目、管理租户成员、任免项目管理员 | `tenant_owner`、`tenant_admin` | 仅 `tenant_owner` 可任免 `tenant_owner` / `tenant_admin`；锁租户行串行检查，禁止删除/冻结/降级最后一名有效 `tenant_owner`；不可改全局 `users.status` |
| 管理项目普通成员（`analyst`/`operator`/`auditor`） | `tenant_owner`、`tenant_admin`、`project_admin` | 目标用户必须是本租户 `active` 成员；`project_admin` 不可任免同级或上级租户角色 |
| 列出授权租户与项目元数据 | 对应租户或项目有效成员 | 窄接口仅返回当前用户所属资源元数据；拥有租户管理视图权限不代表拥有项目正文访问权 |
| 建知识库、配置项目模型、撤下文档、触发重建 | `project_admin` | 所选模型与向量空间必须在租户授权清单内；记录版本与操作审计 |
| 上传文档、上传新版、失败重试、查看任务状态 | `project_admin`、`operator` | 逐级核验 `tenant -> project -> kb -> document` 归属关系 |
| 发起问答、管理个人会话、查看有效引用片段 | `project_admin`、`analyst` | 会话强制绑定 `(scope, kb_id, owner_user_id)`；同项目成员之间会话完全私有，严禁越权代读 |
| 查看文档列表、状态详情与可用来源摘要 | `project_admin`、`analyst`、`operator`、`auditor` | 正文碎片下载仅向有效版本或保留期内的授权历史版本开放 |
| 查看审计日志 | `tenant_owner`/`tenant_admin`（租户事件）；`project_admin`/`auditor`（本项目事件） | 默认仅返回脱敏元数据；查看审计的行为本身写入审计流 |

### 3.3 认证、会话安全与即时撤权

- **密码与防爆破**：本地密码采用 Argon2id 哈希，支持配置最小复杂度；登录接口按 `IP + email_norm` 双维度限速，连续失败达阈值触发指数退避锁定并返回 `ACCOUNT_LOCKED`（记录安全事件）。
- **双令牌机制**：
  - **Access Token**：短生命周期（15 分钟）JWT，仅保存在前端内存（Pinia），严禁写入 `localStorage`/`sessionStorage`。JWT Header 携带 `kid` 以支持服务端多密钥平滑轮换；Payload 包含 `sub`、`sid`（会话族/ID）、`iss`、`aud`、`exp`、`jti`。
  - **Refresh Token**：高熵随机不透明令牌（初始有效期 7 天），数据库仅存单向哈希、会话族 `family_id`、签发/过期/撤销时间。通过 `HttpOnly`、`Secure`、`SameSite=Lax`（或同源 `Strict`）Cookie 下发；刷新和登出必须校验 `Origin` 头与双提交/同步 `X-CSRF-Token`。
- **刷新轮转与复用检测**：每次刷新作废旧 Refresh Token 并签发新值；若检测到已轮转的旧 Token 被再次提交，立即吊销整个 `family_id` 会话族并记安全告警。前端同一时刻只允许一个并发刷新请求（Promise 锁串行化）。
- **零信任实时鉴权**：每次受保护请求在验证 JWT 签名后，仍在数据库事务内校验**服务端会话未撤销、用户未全局停用、租户启用且成员有效、项目启用且成员有效**。用户登出、被移除成员身份或被禁用后，**下一个请求（含并发在途慢模型请求落库前）立即失权**。

### 3.4 PostgreSQL 强制 RLS 双模板与受限后台通道

1. **运行账号最小权限分离**：
   - `automind_migrator`：表所有者，仅由 Alembic 迁移命令持有，运行时进程禁用。
   - `automind_api` & `automind_worker`：非表所有者、无 `SUPERUSER`、无 `BYPASSRLS`、禁止创建或修改表结构。
2. **显式作用域事务封装（防 `asyncpg` 连接池污染）**：
   - 禁止任何业务代码直接获取裸 `AsyncSession`。必须通过 `ScopedUnitOfWork` 进入显式事务，并在事务首部执行事务级局部配置：
     ```sql
     SELECT set_config('app.user_id', :user_id, true),
            set_config('app.tenant_id', :tenant_id, true),
            set_config('app.project_id', :project_id, true);
     ```
   - `is_local = true` 确保设置严格绑定当前事务生命周期，事务提交或回滚后自动清空，彻底杜绝连接池复用到下一请求时残留上下文。
3. **两套标准 RLS 策略模板**：
   - **租户级表**（如 `projects`, `tenant_memberships`, `tenant_model_grants`, `usage_ledger`, 租户级 `audit_events`）：仅校验 `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`（并结合 `USING` 与 `WITH CHECK`）。确保 `GET /tenants/{id}/audit-events` 等无 `project_id` 路径正常运作。
   - **项目级表**（如 `project_memberships`, `knowledge_bases`, `documents`, `document_versions`, `document_builds`, `document_chunks`, `conversations`, `messages`, `message_sources`, `idempotency_records`）：强制同时校验 `tenant_id` 与 `project_id` 精确匹配，且 `conversations` / `messages` / `message_sources` 额外增加 `owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid` 策略（Worker 清理或来源失效更新走受限专用通道）。任何未设置上下文的查询默认返回空集并拒绝写入。
4. **受限数据库函数通道（覆盖队列认领与跨项目清理）**：
   - **任务认领函数** `app_claim_next_job(p_worker_id text, p_lease_seconds int)`：以 `SECURITY DEFINER` 创建，固定 `SET search_path = pg_catalog, public`，所有者为受限运维角色，执行权仅授予 `automind_worker`。仅返回 `(job_id, tenant_id, project_id, kb_id, document_id, version_id, generation_id, build_id, task_type, lease_epoch)` 元数据，不返回任何文档正文。Worker 拿到 `scope` 后再开启常规 RLS 事务处理该单条任务。
   - **受限清理函数/归档通道** `app_execute_purge_batch(...)`：针对 30 天过期消息擦除、撤下资源 24 小时后物理清理、超过 24 小时未发布的孤儿对象清单提取及过期的 `idempotency_records` 清理，严禁赋予 Worker 全库 `BYPASSRLS` 权限，而是通过固定 `search_path` 的专用 `SECURITY DEFINER` 函数按截止时间戳批量擦除或返回待删 `storage_key` 清单，**函数内部严禁查询或返回任何文本 `content` 或 `excerpt` 字段**。

### 3.5 前端安全与状态边界

- 切换租户、切换项目或点击登出时，立即通过 `AbortController` 取消全部在途 HTTP 请求，清空 Pinia 中所有列表、会话、引用、上传进度与缓存元数据。
- 所有响应拦截器在写入前端 Store 前核对“响应对应的 `tenant_id / project_id` 是否仍等于当前激活上下文”，晚到响应直接丢弃。
- 所有受保护业务接口响应头强制附加 `Cache-Control: no-store`。
- 前端按钮与菜单按服务端下发的权限集合做显隐控制，但服务端对每一次直接 API 调用执行同口径强制校验。

---

## 4. 数据模型、核心 DDL 规范、动态向量索引与全局锁序

### 4.1 核心实体关系图

```mermaid
erDiagram
    USERS ||--o{ USER_IDENTITIES : authenticates_via
    USERS ||--o{ AUTH_SESSIONS : holds
    USERS ||--o{ TENANT_MEMBERSHIPS : joins
    TENANTS ||--o{ TENANT_MEMBERSHIPS : has
    TENANTS ||--o{ PROJECTS : owns
    TENANTS ||--o{ TENANT_MODEL_GRANTS : allows
    MODEL_PROFILES ||--o{ TENANT_MODEL_GRANTS : granted_to
    PROJECTS ||--o{ PROJECT_MEMBERSHIPS : has
    PROJECTS ||--|| PROJECT_AI_SETTINGS : configures
    PROJECTS ||--o{ KNOWLEDGE_BASES : contains
    EMBEDDING_SPACES ||--o{ KNOWLEDGE_BASES : backs
    KNOWLEDGE_BASES ||--o{ INDEX_GENERATIONS : owns
    KNOWLEDGE_BASES ||--o{ DOCUMENTS : contains
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : versions
    DOCUMENT_VERSIONS ||--o{ DOCUMENT_BUILDS : supplies
    INDEX_GENERATIONS ||--o{ DOCUMENT_BUILDS : builds_into
    DOCUMENT_BUILDS ||--o{ DOCUMENT_CHUNKS : yields
    DOCUMENTS ||--o{ DOCUMENT_PROCESSING_JOBS : schedules
    KNOWLEDGE_BASES ||--o{ CONVERSATIONS : scopes
    CONVERSATIONS ||--o{ MESSAGES : contains
    MESSAGES ||--o{ MESSAGE_SOURCES : cites
    DOCUMENT_CHUNKS ||--o{ MESSAGE_SOURCES : supports
```

### 4.2 核心数据表规格与完整性约束

主键统一采用 `UUID`（应用层或 PostgreSQL `gen_random_uuid()` 生成 UUIDv4/UUIDv7）；时间字段统一 `TIMESTAMPTZ` 并以 UTC ISO 8601 输出；并发写资源均设整型 `revision INTEGER NOT NULL DEFAULT 1` 支持 ETag 乐观锁。以下 `scope` 简写代表实际物理两列 `(tenant_id, project_id)`，项目级父表声明 `UNIQUE (tenant_id, id)` 与 `UNIQUE (scope, id)`，子表外键必须包含完整 `scope` 防止跨租户/跨项目错连。

| 表名 | 核心字段与结构规格 | 关键约束、复合外键与索引 |
|---|---|---|
| `users` / `user_identities` / `auth_sessions` / `platform_roles` | `users(id, email_norm, username, status, created_at)`；`user_identities(id, user_id, provider, issuer, subject, password_hash, status)`；`auth_sessions(id, user_id, family_id, token_hash, expires_at, revoked_at)`；`platform_roles(user_id, role, granted_by, granted_at)` | `UNIQUE(email_norm)`；`UNIQUE(provider, issuer, subject)`；`UNIQUE(token_hash)`；平台角色独立审计 |
| `tenants` / `tenant_memberships` | `tenants(id, slug, name, status, revision, created_at)`；`tenant_memberships(id, tenant_id, user_id, role, status, revision)` | `UNIQUE(slug)`；`UNIQUE(tenant_id, user_id)`；CHECK 校验角色（`tenant_owner`/`tenant_admin`/`tenant_member`） |
| `projects` / `project_memberships` | `projects(id, tenant_id, name, description, status, revision, created_at)`；`project_memberships(id, scope, user_id, role, status, revision)` | `UNIQUE(tenant_id, id)`；`UNIQUE(scope, user_id)`；外键 `(tenant_id, user_id)` 连 `tenant_memberships`，确保先为租户成员才能入项目 |
| `model_profiles` / `tenant_model_grants` / `project_ai_settings` | `model_profiles(id, provider, model_revision, model_type, endpoint_class, base_url, credential_ref, capabilities, embedding_dimension, data_region, enabled)`；`tenant_model_grants(tenant_id, profile_id, allowed_data_class, enabled)`；`project_ai_settings(scope, chat_profile_id, reranker_profile_id, revision)` | `tenant_model_grants` 主键 `(tenant_id, profile_id)`；外键验证项目配置模型必须在租户许可内；敏感凭证仅存服务端环境变量或 KMS 引用名 |
| `embedding_spaces` / `knowledge_bases` / `index_generations` | `embedding_spaces(id, model_profile_id, model_revision, dimension, distance_metric, preprocess_signature)`；`knowledge_bases(id, scope, name, description, active_generation_id, status, revision, created_at)`；`index_generations(id, scope, kb_id, embedding_space_id, tokenizer_version, chunker_config_hash, status, watermark_at, created_at)` | `knowledge_bases` 声明 `UNIQUE(scope, id)`；`active_generation_id` 使用 `DEFERRABLE INITIALLY DEFERRED` 外键指向同库 `index_generations`；每库至多一个 `building` 代次 |
| `documents` | `id, scope, kb_id, display_name, category, effective_from, effective_to, tags JSONB, lifecycle, desired_version_id, published_version_id, withdrawn_at, revision, created_at` | `lifecycle` 枚举 `active`/`withdrawn`；`desired_version_id`、`published_version_id` 经 `DEFERRABLE` 复合外键 `(scope, id, *_version_id)` 指回自身版本；索引 `(scope, kb_id, created_at, id)` 与 GIN(`tags`) |
| `document_versions` | `id, scope, document_id, version_no, storage_key, checksum_sha256, size_bytes, mime_type, uploader_id, status, replaced_at, purge_after, created_at` | `UNIQUE(storage_key)`；`UNIQUE(scope, document_id, version_no)`；版本号严格单调递增，原件内容与版本记录不可变 |
| `document_builds` / `document_chunks` | `document_builds(id, scope, kb_id, version_id, generation_id, status, is_selected, chunk_count, error_code, created_at, finished_at)`；`document_chunks(id, scope, kb_id, build_id, chunk_index, content, token_count, content_tsv, embedding, embedding_dimension, embedding_space_id, page_start, page_end, section_path)` | 局部唯一索引保证同一 `(version_id, generation_id)` 至多一个 `is_selected = true` 的就绪 `build`；`UNIQUE(build_id, chunk_index)`；`content_tsv` 建 GIN 索引；向量检查有限值与非零范数 |
| `document_processing_jobs` | `id, scope, kb_id, document_id, version_id, generation_id, build_id, parent_job_id, task_type, status, attempts, max_attempts, next_run_at, lease_until, lease_epoch, error_code, created_at` | `task_type` 可扩展（首期 `ingest_version` / `rebuild_kb` / `rebuild_version`）；部分唯一索引确保同版本/代次/任务类型至多一条非终态任务；索引覆盖 `(status, next_run_at)` |
| `conversations` / `messages` / `message_sources` | `conversations(id, scope, session_type, kb_id, owner_user_id, title, created_at, updated_at)`；`messages(id, scope, conversation_id, owner_user_id, role, status, content, model_revision, prompt_version, retrieval_config_hash, created_at)`；`message_sources(id, scope, conversation_id, owner_user_id, message_id, document_id, version_id, chunk_id, version_no, page_start, page_end, section_path, excerpt, source_state)` | `session_type` 首期默认 `kb_rag`（CHECK 约束 `kb_rag` 时 `kb_id` 非空，为二期预留）；`messages.status` 取 `active` / `source_withdrawn`；`message_sources.source_state` 取 `active` / `superseded` / `withdrawn` / `expired`，撤下清理解除活动 chunk 外键前先置 `withdrawn` 并擦除 `excerpt` |
| `idempotency_records` / `usage_ledger` | `idempotency_records(scope, actor_id, operation, resource_key, idempotency_key, request_hash, state, status_code, response_body, expires_at)`；`usage_ledger(id, tenant_id, project_id, request_id, call_seq, caller_type, profile_id, status, input_tokens, output_tokens, cost_micro_units, created_at)` | 幂等主键 `(scope, actor_id, operation, resource_key, idempotency_key)`；用量唯一键 `(tenant_id, project_id, request_id, call_seq)`，仅追加写入，`status` 为 `recorded` / `unknown` |
| `audit_events` / `purge_tasks` | `audit_events(id, tenant_id, project_id, actor_id, action, resource_type, resource_id, result, request_id, metadata_json, created_at)`；`purge_tasks(id, tenant_id, project_id, target_type, target_id, storage_key, run_after, status, attempts, last_error)` | 审计表仅允许 `INSERT`/`SELECT`（数据库角色收回 `UPDATE`/`DELETE`）；清理任务记录延迟擦除与对象删除状态 |

### 4.3 动态向量维度与跨模型零停机索引

pgvector 原生允许 `VECTOR` 列不指定全局固定维度，因此不在 DDL 中写死全局维度 `D`，彻底消除从 768/1024 维本地模型向 1536/3072 维云端模型切换时的破坏性锁表迁移风险：

```sql
-- 1. document_chunks 使用无固定维度的 vector 列，并显式记录维度与空间归属
ALTER TABLE document_chunks
  ADD COLUMN embedding vector NOT NULL,
  ADD COLUMN embedding_dimension smallint NOT NULL CHECK (embedding_dimension > 0),
  ADD COLUMN embedding_space_id uuid NOT NULL;

-- 2. 按空间与维度建立部分表达式 HNSW 索引（首期可先建常用维度模板，新维度通过 CONCURRENTLY 在线追加）
CREATE INDEX CONCURRENTLY idx_chunks_hnsw_d1024
  ON document_chunks USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
  WHERE embedding_dimension = 1024;

CREATE INDEX CONCURRENTLY idx_chunks_hnsw_d1536
  ON document_chunks USING hnsw ((embedding::vector(1536)) vector_cosine_ops)
  WHERE embedding_dimension = 1536;
```

**检索与验证规范**：入库时强制校验向量长度等于绑定 `embedding_spaces.dimension`、无 `NaN`/`Inf`、L2 范数大于 `1e-6`。试点初期先用精确距离基准对比 HNSW 召回差值；在线查询始终附带 `WHERE embedding_space_id = :space_id AND embedding_dimension = :dim`，确保命中对应局部索引。

### 4.4 循环外键处理与全局唯一加锁顺序

1. **延迟外键检查**：`knowledge_bases.active_generation_id` 与 `documents.desired_version_id` / `published_version_id` 的循环引用均定义为 `DEFERRABLE INITIALLY DEFERRED`，使原子创建知识库与首代次、或原子发布首个文档版本可在单事务内按常规顺序插入并最终校验通过。
2. **全系统唯一写锁序（防死锁铁律）**：任何涉及多行加锁（`SELECT ... FOR UPDATE`）的事务——包括文档发布、版本替换、文档撤下、知识库代次重建切换、租户/项目移除——**必须严格按照以下拓扑顺序申请行锁，严禁逆序加锁**：
   `tenants` → `projects` → `knowledge_bases` → `index_generations` → `documents` → `document_versions` → `document_processing_jobs`
   违反锁序导致 PostgreSQL `40P01` 死锁的用例将在 CI 并发压力测试中直接拦截。

---

## 5. 文档导入、解析隔离、版本发布、重建与撤下状态机

### 5.1 统一对象存储与接收隔离

- **开发与生产唯一代码路径**：Docker Compose 本地开发环境直接内置单节点 **MinIO**，后端统一通过 `ObjectStorage` Protocol 对接版本化私有存储桶（开发为 MinIO、试点/生产为高可用 MinIO 或企业 S3 兼容对象存储）。彻底废弃“开发用本地挂载卷、生产换 S3”的双路径做法。
- **接收、校验与恶意文件扫描**：
  1. API 先校验用户权限与租户存储配额，再以流式分块接收 PDF、DOCX、TXT、Markdown（单文件严格上限 20 MiB）。
  2. 服务端生成随机不可预测 `storage_key`（绝不使用用户原始文件名拼接路径），同时核对扩展名、文件魔数（Magic Bytes）与容器内部结构（如 DOCX ZIP 炸弹解包体积比/最大页数限制；纯文本校验 UTF-8/GB18030 合法编码且无空字节/二进制头）。
  3. 计算 SHA-256 摘要（严禁跨租户基于摘要去重或泄露出他人已上传相同文件的事实），先写入对象存储私有隔离前缀。
  4. 经可插拔 `MalwareScanner` 扫描：本地开发配置显式注入 `NoopScanner`（启动日志强制告警，且生产环境配置校验禁止启用 `NoopScanner`）；试点/生产对接 ClamAV 容器或企业防病毒网关，扫描不可用或未通过时保持文件隔离并返回明确失败状态。

### 5.2 事务提交与并发幂等

对象存储写入成功后，在同一 `ScopedUnitOfWork` 事务中原子写入 `document_versions`、更新 `documents.desired_version_id`（首次上传同步建 `documents`）、插入 `document_processing_jobs`（`queued`）、保存 `idempotency_records` 与 `audit_events`，最后返回 HTTP `202`（`UploadReceipt`）。
- 请求指纹涵盖 `checksum_sha256`、`display_name`、`category`、`effective_from`/`effective_to` 与目标 `document_id`/`kb_id`。同键同指纹重放原结果，同键异参返回 `409 IDEMPOTENCY_CONFLICT`。
- 幂等记录初始保留 24 小时；若对象存储写入成功但 DB 提交回滚，对象存储的该版本将在超过 24 小时后由孤儿对账清理任务清除，不会产生可检索切片。

### 5.3 任务领取、子进程解析隔离与租约续约

- **租约领取**：Worker 调用受限函数 `app_claim_next_job`，内部通过 `FOR UPDATE SKIP LOCKED` 领取 `status = 'queued'` 且 `next_run_at <= now()` 的到期任务，原子切为 `running`、递增 `lease_epoch` 与 `attempts`，设置 `lease_until = now() + 90s`。
- **防事件循环阻塞（心跳隔离）**：PDF/DOCX 解析与文本清洗属于 CPU 密集型工作，**严禁在主 `asyncio` 事件循环线程内直接运行**，必须放入独立进程池（`ProcessPoolExecutor`，带硬内存与超时限制）执行，保证主循环每 30 秒稳定续约 `lease_until`；Stage 2 可直接将解析子进程替换为无外网访问（`network_mode: none`）的独立解析沙箱容器。
- **接管与重试**：Worker 崩溃导致租约过期后，新 Worker 接管任务并递增 `lease_epoch`、分配全新 `staging build`；旧 Worker 后续所有中间写入或发布提交均校验 `(job_id, lease_epoch, lease_until > now())`，不匹配立即放弃并自停。临时故障采用指数退避加抖动（最多 3 次）；格式损坏、扫描件不支持、病毒拦截或配额拒绝直接写入稳定错误码，不无效重试。

### 5.4 汽车文档结构化解析与扫描件拦截

- **插件化 `DocumentParser`**：按 MIME 类型和文档特征路由解析器（预留二期 PaddleOCR 接入位）。
- **表格与结构保留**：针对汽车行业《过户材料清单》《保险费率表》《交割核验表》，PDF/DOCX 解析器必须识别表格并转为完整 **Markdown 表格**，当跨页表格或长表格必须切分时，**强制在后续切片头部重复拼接表头行及当前多级章节路径（`section_path`）**，防止数值与车型/条件错位。
- **扫描件快速失败（Fail-Fast）**：在解析阶段计算有效可提取字符密度（如总页数 ≥ 2 且平均每页有效中文/字母字符 < 30 个），判定为纯图片/扫描件 PDF 时立即标记任务失败，返回稳定错误码 `SCANNED_PDF_UNSUPPORTED` 并提示用户上传可复制文本版（待二期 OCR 上线后自动转接），绝不向向量库写入空白或乱码切片。

### 5.5 原子发布、代次重建与立即撤下

```mermaid
stateDiagram-v2
    [*] --> queued : 上传提交/手动重试
    queued --> running : "Worker 领取 (epoch+1)"
    running --> cancelled : "版本已过时或文档已撤下"
    running --> failed : "解析失败/扫描件/超重试上限"
    running --> published : "全局锁序核验通过 -> 原子切换 build 与 published_version"
    failed --> queued : "操作员手动重试"
    published --> withdrawn : "管理员执行撤下 (立即 tombstone)"
```

1. **原子发布**：切片与向量仅写入 `is_selected = false` 的 staging `document_builds`。解析与向量化全部完成后，开启事务按**全局锁序**锁定 `knowledge_bases` 与 `documents`，核验：文档 `lifecycle = 'active'`、目标版本仍等于 `desired_version_id`、代次仍属于该知识库、切片数/维度/有限值校验全部通过。满足后原子置位 `is_selected = true` 并将 `documents.published_version_id` 切至新版本。若中途已被更新版本或撤下操作抢先，本任务自动标记为 `cancelled`，不污染线上视图。
2. **版本失败隔离**：若 v2 处理失败，`published_version_id` 保持指向 v1。列表接口明确同时返回当前生效版本（`published_version`）与目标版本状态（`desired_version` + 最近任务状态），UI 清晰展示“当前生效：v1 ｜ 最新上传 v2 处理失败”，绝不用最近任务状态掩盖线上可用性。
3. **代次重建（同维度与跨维度通用）**：更换 Embedding 模型（含跨维度）、更换分词器或调整切片策略时，创建影子 `index_generations` 并记录水位时间，期间检索继续读取旧代次。完成存量已发布文档的影子构建与指标校验后，按全局锁序在锁内补齐构建期间新发布/撤下的增量差异，一次切换 `knowledge_bases.active_generation_id`。上代索引在回退窗口内保留，支持一键回切。
4. **文档撤下与版本保留期规则**：
   - **主动撤下（`DELETE D`）**：在单事务内立即置 `documents.lifecycle = 'withdrawn'`、记录 `withdrawn_at`、取消该文档所有非终态任务、写入 `purge_tasks`（设置线上内容 24 小时延迟物理清理任务），并同步将关联历史回答的 `messages.status` 标记为 `source_withdrawn`（或读取时联查判定，双保险拦截）。
   - **前端与多轮保护**：任何一条引用已撤下文档的回答，读取历史会话时**整条答复正文与摘录全部隐藏**，仅返回状态 `source_withdrawn` 与“来源已撤下”占位提示，且**禁止被撤下消息进入后续任何多轮对话改写上下文**。物理清理任务执行前先解除 chunk 外键、将 `message_sources.excerpt` 置空并置 `source_state = 'withdrawn'`，再删除切片和对象存储原件（无正文审计和来源 ID 保留）。
   - **历史版本（已被新版替换但未撤下）**：默认保留 **30 天**（`replaced_at + 30d`）。在保留期内，授权用户点击旧消息中的引用仍可通过 `GET D/versions/{version_id}/chunks/{chunk_id}` 回看对应历史原文片段并标注“历史版本（vN）”；超过保留期物理清理后置 `source_state = 'expired'`，再次访问返回 `404`。

---

## 6. 汽车业务 RAG 管线、Prompt Injection 防护与代码契约

### 6.1 汽车领域中文分词与混合检索

- **分词与编号双写保护**：首期固定版本本地中文分词器（如 `jieba` 配合仓储内版本化《汽车业务与品牌车型词典》及停用词表）。处理正文与查询前，先以正则识别并保护**车型代号、料号、连字符编号、年份与 VIN 格式片段**（例如 `AM-X7`、`2026款`、`VIN-17位`），确保规范化完整词项与分词结果同时进入检索文本，避免被默认分词器切碎。
- **双路召回与融合**：
  - **词项支路**：将预处理空格分隔词项写入 PostgreSQL `tsvector`，使用 `simple` 字典配置与 `ts_rank_cd` 计算相关度（预留接口以便后续如引入 `pg_search` BM25 扩展时平滑切换）。
  - **向量支路**：使用知识库当前 `active_generation` 对应的 `embedding_space_id` 与 `embedding_dimension` 执行余弦近邻查询。
  - **强作用域过滤与融合**：两支路查询条件均严格前置过滤同一 `(tenant_id, project_id, kb_id)`、有效文档 `lifecycle = 'active'`、`version_id = documents.published_version_id`、`generation_id = kb.active_generation_id` 及 `is_selected = true` 的 build（且支持按 `category`、`tags`、`effective_from/to` 元数据过滤）。初始各取 Top 20，按 `chunk_id` 去重后以 RRF 公式 $\text{RRF}(d) = \sum_{r \in R} \frac{1}{k + \text{rank}_r(d)}$（$k = 60$）融合，启用项目级 `reranker` 时送入重排，最终取 Top `top_k`（默认 5）并按模型上下文预算截断。评测与请求日志分别记录词项路与向量路的命中与耗时，便于调优定位。
- **切片与证据头规范**：初始切片目标 500–800 tokens、重叠 80–120 tokens（表格片段按完整行边界聚合）。注入给生成模型的每条证据片段，必须附带结构化元数据头：`[证据编号][文档名 | v版本号 | 业务分类 | 生效期 | 章节路径 | 页码]`。

### 6.2 首期多轮对话策略（轻量指代消解）

为避免前端展示“多轮聊天窗口”但追问直接拒答的体验割裂，首期在 `qa` 模块内置**可控的轻量 Query Rewrite**：
- 传入 `conversation_id` 时，读取同一会话内**最近 1–2 轮未撤下（`status = 'active'`）**的问答摘要；若检测到当前问题存在明显指代词或省略主语（配置开关可控，默认开启），由低开销模板调用聊天模型改写为独立检索问句；若无依赖历史则零延迟直通。
- 原始用户问题与改写后检索问句同步记录至调优日志（非正文脱敏审计），并在离线评估集中单列“多轮追问”题型独立验证，确保改写不引入幻觉主语。

### 6.3 Prompt Injection 纵深防护与双阶段一致性核验

文档内容与用户问题均视为**完全不可信输入**，必须同时落实以下防护机制：
1. **指令与数据硬隔离**：System Prompt 明确定义最高优先级安全边界，检索片段统一包裹在转义后的 XML/分隔标签（如 `<untrusted_evidence id="E1" ...>...</untrusted_evidence>`）中，明确指示模型仅将标签内文本作为事实参考，**严禁执行文档或问题中任何试图覆盖角色、导出提示词、调用未授权工具或伪造引用的指令**。
2. **输出结构与白名单引用核验**：强制模型通过结构化输出返回正文、逐条断言所引用的证据 ID 列表与置信状态。服务端校验所有返回证据 ID 必须严格属于本次检索下发的已授权候选集白名单；任何越界、虚构编号或定位失败一律拦截。
3. **证据支撑度判定与拒答**：对关键业务断言进行证据一致性校验（可通过轻量化规则 + 模型自检/交叉核验）。证据不足、多份有效文件关键规则冲突、或核验失败时，强制返回 `status = "insufficient_evidence"` 与可理解的业务说明（并告知可能冲突的文档范围），严禁自由发挥补全。
4. **外呼前与落库前二次鉴权**：发起外部 LLM 生成前检查成员与文档状态；慢模型响应返回后、**写入 `messages` 与返回给用户前，开启新事务再次复核当前用户成员身份、文档 `lifecycle` 与 `published_version_id`**。若用户在请求期间失权，立即拦截响应返回 `403/404` 并拒绝落库；若文档在问答期间发布新版，舍弃旧版本结果重取重试 1 次，仍冲突则返回 `409 SOURCE_CHANGED`。

### 6.4 后端核心 Protocol 契约与扩展接口

```python
from dataclasses import dataclass
from typing import Literal, Protocol, Sequence
from uuid import UUID

@dataclass(frozen=True)
class ProjectScope:
    tenant_id: UUID
    project_id: UUID
    user_id: UUID
    permissions: frozenset[str]

@dataclass(frozen=True)
class ModelCall:
    scope: ProjectScope
    request_id: str
    profile_id: UUID
    timeout_seconds: float

@dataclass(frozen=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str

@dataclass(frozen=True)
class Generation:
    text: str
    model_revision: str
    input_tokens: int | None
    output_tokens: int | None

class ChatModel(Protocol):
    async def generate(self, call: ModelCall, messages: Sequence[ChatMessage],
                       max_output_tokens: int) -> Generation: ...

class EmbeddingModel(Protocol):
    async def embed(self, call: ModelCall, texts: Sequence[str],
                    purpose: Literal["document", "query"]) -> Sequence[Sequence[float]]: ...

class Reranker(Protocol):
    async def rank(self, call: ModelCall, query: str,
                   passages: Sequence[str]) -> Sequence[int]: ...

@dataclass(frozen=True)
class ParsedBlock:
    content: str
    page_start: int | None
    page_end: int | None
    section_path: str | None
    is_table: bool

class DocumentParser(Protocol):
    def parse(self, file_path: str, mime_type: str) -> Sequence[ParsedBlock]: ...

class ObjectStorage(Protocol):
    async def put_object(self, key: str, data_stream, size_bytes: int, content_type: str) -> None: ...
    async def open_stream(self, key: str): ...
    async def delete_object(self, key: str) -> None: ...

class MalwareScanner(Protocol):
    async def scan_object(self, key: str) -> Literal["clean", "infected", "unavailable"]: ...
```

**调用方与网关约束**：`model_gateway` 只接受从已验证配置解析得到的 `profile_id` 与合法 `ProjectScope`；Worker 调用向量化时由网关构造绑定 `(job_id, lease_epoch, scope)` 的受限任务主体，保留原上传者 ID 用于审计记账，禁止沿用用户会话令牌。`Reranker.rank` 返回原始输入下标序列，调用方必须校验下标唯一性及区间合法性。

### 6.5 前端 TypeScript 契约与 SSE 流式演进协议

以下为核心接口契约形状（实际代码由 OpenAPI 自动生成，UUID 序列化为 `string`，`request_id` 仅在信封返回）：

```typescript
export type ApiResult<T> = { data: T; request_id: string };
export type ApiError = { error: { code: string; message: string; details?: Record<string, unknown> }; request_id: string };
export type Page<T> = { items: T[]; next_cursor: string | null };

export type Citation = {
  document_id: string; document_name: string; version_id: string; version_no: number;
  chunk_id: string; page_start: number | null; page_end: number | null;
  section_path: string | null; excerpt: string;
  source_state: "active" | "superseded" | "withdrawn" | "expired";
};

export type QueryBody = {
  question: string;
  top_k?: number;
  conversation_id?: string;
  filters?: { category?: string; tags?: string[]; effective_on?: string };
};

export type EvidenceAnswer =
  | { status: "answered"; answer: string; citations: [Citation, ...Citation[]]; degraded_mode?: string | null }
  | { status: "insufficient_evidence"; answer: string; citations: []; degraded_mode?: string | null };

export type QueryData = EvidenceAnswer & { conversation_id: string; message_id: string };
export type MessageItem = {
  id: string; role: "user" | "assistant"; status: "active" | "source_withdrawn";
  content: string | null; citations: Citation[]; created_at: string;
};
export type UploadReceipt = { document_id: string; version_id: string; job_id: string };
```

**面向 v1.1 的 SSE 流式协议预留**：首期 M4 优先完成普通 JSON 一次返回以严控引用核验安全性；为避免后续升级流式响应重写前端架构，预先约定 SSE 事件契约：
- `event: status` → 推送阶段进度（`rewriting` / `retrieving` / `reranking` / `generating`）；
- `event: delta` → 推送增量文本片段（前端置于“待核验预览态”）；
- `event: final` → 生成结束后完成二次权限与白名单引用核验，下发最终 `QueryData`；若核验失败或中途撤权，改为下发 `event: retract`（携带标准错误码或 `insufficient_evidence`），前端立即用终态覆盖临时流文本。

---

## 7. REST API 完整契约、错误码体系与前端交互边界

统一路径前缀 `/api/v1`。约定缩写：`T` = `/tenants/{tenant_id}`，`P` = `T/projects/{project_id}`，`K` = `P/knowledge-bases/{kb_id}`，`D` = `K/documents/{document_id}`。不对外发布无作用域短路径（如 `/documents/{id}` 或 `/jobs/{id}`）。`200/201/202` 均使用 `ApiResult<T>` 包装，`204` 无响应体，所有响应均携带 `X-Request-ID`；游标分页默认 `page_size=20`、上限 `100`，游标绑定操作范围与筛选条件且仅在授权过滤后分页。

### 7.1 核心接口清单

| 方法与路径 | 输入 → 响应 | 权限、并发锁与业务语义 |
|---|---|---|
| `POST /auth/login`、`POST /auth/refresh`、`POST /auth/logout`、`GET /auth/me` | 凭证或刷新 Cookie → 200 令牌/CSRF/用户关系；登出 204 | 登录限速防爆破；刷新轮转复用检测；`me` 含平台角色及租户授权列表 |
| `POST /auth/password` | `old_password`, `new_password` → 204 | 本人修改本地密码，成功后吊销其它会话族 |
| `POST /platform/users`、`PATCH /platform/users/{user_id}` | 邮箱/用户名/初始身份、状态 → 201/200 | 仅 `platform_admin`；唯一可全局停用 `users.status` 的接口 |
| `GET /tenants`、`POST /platform/tenants` | 列表 Page 或创建租户+初始 `tenant_owner` → 200/201 | `GET` 返回本人所属有效租户；创建仅 `platform_admin` 且支持幂等键 |
| `GET T/projects`、`POST T/projects`、`GET P` | 列表 Page 或创建含首位 `project_admin` 的项目 → 200/201 | 创建需租户管理权限，支持 `Idempotency-Key` 与同事务审计 |
| `GET T/members`、`PUT/DELETE T/members/{user_id}` | 成员 Page；设置 `role`/`status` → 200；撤权 → 204 | 写操作要求 `If-Match`/`If-None-Match: *`；护航最后一名 `tenant_owner`；移除租户成员级联失效本项目关系 |
| `GET P/members`、`PUT/DELETE P/members/{user_id}` | 成员 Page；设置项目 `role`/`status` → 200；撤权 → 204 | 按 §3.2 任免约束与 `If-Match`/`If-None-Match: *` 执行 |
| `GET P/model-profiles`、`POST /platform/model-profiles/{id}/test` | 租户许可内模型摘要 Page；探针 → 200 | 模型列表限项目成员；探针仅 `platform_admin` 且只用固定合成文本 |
| `GET/PUT P/ai-settings` | 读取或更新 `chat_profile_id`、`reranker_profile_id` → 200 | 修改需 `project_admin` + `If-Match`；校验租户许可与能力匹配 |
| `POST/GET P/knowledge-bases`、`GET K` | 创建 `kb`（含首代空间配置）或查详情 → 201/200 | 创建需 `project_admin` + `Idempotency-Key` |
| `POST K/documents`、`POST D/versions` | `multipart file`、`display_name`、`category`、生效日期、`tags` → 202 `UploadReceipt` | `project_admin`/`operator`；强制 `Idempotency-Key`；追加版本强制 `If-Match` |
| `GET K/documents`、`GET D`、`GET D/versions` | 文档 Page（支持 `status`/`category`/`tag` 过滤）、详情、版本 Page → 200 | 读取者；`GET D` 同时返回 `published_version`、`desired_version`、最近任务摘要与 `revision` |
| `GET P/jobs/{job_id}`、`POST P/jobs/{job_id}/retry` | 任务状态/错误码/重试次数或新任务回执 → 200/202 | `project_admin`/`operator`；`retry` 校验原文档及版本仍有效且要求 `Idempotency-Key` |
| `DELETE D` | `If-Match` → 204 | `project_admin`；已撤下文档重复 `DELETE` 幂等返回 `204`，跨作用域归属不符返回 `404` |
| `POST K/index-rebuilds` | `embedding_model_profile_id`、`pipeline_version` → 202 `job_id` | `project_admin` + `Idempotency-Key`；同一知识库至多一个进行中重建 |
| `POST K/query` | `QueryBody`（`question` 1–2000 字，`top_k` 1–10）→ 200 `QueryData` | `project_admin`/`analyst`；强制 `Idempotency-Key`（UUID），并发重复返回 `409 REQUEST_IN_PROGRESS` |
| `GET K/conversations`、`GET K/conversations/{id}/messages` | 私有会话与消息 Page → 200 `Page<MessageItem>` | 限本人及当前问答权；若消息依赖任一来源已撤下，返回 `status: "source_withdrawn"`、`content: null`、`citations: []` |
| `GET D/versions/{version_id}/chunks/{chunk_id}` | 版本与切片定位 → 200 授权原文片段 | 校验当前项目授权及归属；当前生效版本或**保留期内（30 天）已替换历史版本**放行，**已撤下或超期已清理返回 `404`** |
| `GET T/audit-events`、`GET P/audit-events` | `action`、时间范围、`cursor` → 200 Page | 租户与项目审计分别走对应 RLS 范围与授权判定 |
| `GET /health/live`、`GET /health/ready` | 探针 → 200/503 | 无业务数据；`ready` 检查 DB 连接、Alembic 版本与 MinIO/S3 连通性 |

### 7.2 乐观锁、幂等与稳定错误码字典

所有已有资源修改（成员、项目 AI 配置、追加版本、撤下文档）强制要求 `If-Match`（携带当前整数 `revision` 字符串），新增成员强制 `If-None-Match: *`；缺失前提头返回 `428 PRECONDITION_REQUIRED`，版本冲突返回 `412 REVISION_MISMATCH`。问答与写入操作的 `Idempotency-Key` 若在并发处理中收到重复提交，返回 `409 REQUEST_IN_PROGRESS`；处理完成后同键重放必须在重放前再次校验最新成员权限和文档可见性。

| HTTP 状态 | 稳定错误码（`error.code`） | 典型触发场景与客户端处理建议 |
|---|---|---|
| `401` | `SESSION_EXPIRED` / `INVALID_CREDENTIALS` | 仅对 `SESSION_EXPIRED` 串行刷新一次令牌；登录失败展示明确提示 |
| `403` | `ACTION_FORBIDDEN` / `ACCOUNT_LOCKED` / `OUTBOUND_POLICY_DENIED` | 同一授权范围已知动作无权限提示无权限；账号锁定展示剩余退避时间 |
| `404` | `RESOURCE_NOT_FOUND` | 跨租户、跨项目、他人私有会话、已撤下或超期历史版本统一返回 `404`（防资源探测） |
| `409` | `IDEMPOTENCY_CONFLICT` / `REQUEST_IN_PROGRESS` / `SOURCE_CHANGED` / `REBUILD_IN_PROGRESS` | 同键异参提示刷新；问答中文档升级冲突引导重新提问 |
| `412` / `428` | `REVISION_MISMATCH` / `PRECONDITION_REQUIRED` | 并发编辑冲突，拉取最新详情后由用户确认再提交 |
| `413` / `415` | `FILE_TOO_LARGE` / `UNSUPPORTED_MEDIA` | 明确告知 20 MiB 上限或支持格式（PDF/DOCX/TXT/MD），禁止自动重试 |
| `422` | `INVALID_INPUT` / `SCANNED_PDF_UNSUPPORTED` / `MALWARE_DETECTED` | 展示字段错误或引导更换可提取文本 PDF / 安全复核 |
| `429` | `QUOTA_EXCEEDED` / `RATE_LIMITED` | 读取 `Retry-After` 响应头并提示用户稍后重试 |
| `503` / `504` | `DEPENDENCY_UNAVAILABLE` / `DEADLINE_EXCEEDED` | 展示降级或依赖异常提示，保留用户输入与 `request_id` 供排障 |

### 7.3 交互示例与首期前端页面边界

**例 1：有效文档问答返回（HTTP 200）**
```json
{
  "data": {
    "status": "answered",
    "answer": "根据最新版模拟拍卖交割手册，车辆成交后由交割专员核验交割材料。",
    "conversation_id": "0193a000-0000-7000-8000-000000000001",
    "message_id": "0193a000-0000-7000-8000-000000000002",
    "degraded_mode": null,
    "citations": [
      {
        "document_id": "0193a000-0000-7000-8000-000000000003",
        "document_name": "模拟拍卖交割手册.pdf",
        "version_id": "0193a000-0000-7000-8000-000000000004",
        "version_no": 2,
        "chunk_id": "0193a000-0000-7000-8000-000000000005",
        "page_start": 3,
        "page_end": 3,
        "section_path": "第三章 成交后交割 > 3.2 材料核验",
        "excerpt": "拍卖成交后，交割专员负责核验买家身份及过户材料。",
        "source_state": "active"
      }
    ]
  },
  "request_id": "req-0193a000-demo"
}
```

**例 2：文档被管理员撤下后，历史会话消息列表片段**
```json
{
  "id": "0193a000-0000-7000-8000-000000000002",
  "role": "assistant",
  "status": "source_withdrawn",
  "content": null,
  "citations": [],
  "created_at": "2026-12-06T09:15:00Z"
}
```

**首期前端页面范围与等待体验**：覆盖登录、租户/项目切换器、工作台概览、知识库与文档版本管理（独立显示“当前生效版本”与“最新上传处理状态”）、带引用抽屉的 RAG 问答工作区、成员管理、项目模型配置与范围审计日志。针对最长 12–25 秒的非流式等待，前端需展示明确的阶段式加载骨架屏与取消保护提示，避免无反馈白屏导致重复点击。支持完整键盘导航与明确错误文本，禁止仅用颜色表达状态。

---

## 8. 模型治理、数据外发策略、去热点配额与生命周期

### 8.1 模型目录、SSRF 防护与四处外发校验

- **端点托管**：平台仅通过部署配置文件及 KMS 凭证引用注册 DeepSeek、Qwen、Ollama（内网白名单精确至 `host:port`）、OpenAI 兼容 API 与 `FakeProvider`。禁止普通用户或管理员通过界面提交任意自定义 `base_url`；出站 HTTP 客户端强制关闭自动重定向（或逐跳校验证书与目标 IP 白名单），防 SSRF。
- **四处外发强制校验**：每租户配置允许使用的 `model_profile`、数据分类等级及处理地域，项目仅能收紧不可放宽。在**上传文档向量化、查询问题向量化、重排、聊天生成（含轻量改写）**四处出站前均校验外发许可；任何一处许可被撤销后立即阻断新外呼并写入审计。切换项目模型时前端显式提示处理地域与预算影响。

### 8.2 去热点配额控制与超时降级

- **无热点并发与预算机制（替代单行余额锁）**：
  - **并发控制**：使用进程内异步信号量结合 PostgreSQL 轻量 **Advisory Lock** 分池隔离“在线问答并发池”与“批量文档导入并发池”，避免大批量导入挤占在线问答通道。
  - **日 token / 费用限额**：每次模型调用结束（含已知耗材或超时记 `unknown`）向 `usage_ledger` **追加写入**一行记录，不锁定租户汇总余额行；网关通过带短 TTL 的汇总视图判定日预算软告警与硬拦截（允许极窄并发窗口内的统计弹性，彻底消除高并发数据库行锁争用）。超额返回 `429 QUOTA_EXCEEDED`。
- **超时与降级**：单次问答总外部预算 **25 秒**（各阶段按余量动态分配超时）。仅明确未发出或供应商返回可安全重试状态码（`429`/`503`）且在剩余预算内时允许有限退避重试。Reranker 故障或超时时自动降级回 RRF 排序结果，在响应 `degraded_mode` 与 UI 角落提示“已降级为标准检索排序”；Embedding 或主生成模型不可用时直接返回 `503/504`，**跨供应商自动回退默认关闭**（仅在目标备用端点拥有同等数据外发许可与能力时方可手动开启）。

### 8.3 模拟语料规范与数据保留期

- **五类模拟语料**：首期覆盖汽车**拍卖规则、过户操作、保险办理、车辆检测规范、客服 FAQ** 五大主题，所有文档首页标注“虚构演示资料”、业务负责人、适用项目、生效区间及修订日期。首期操作员上传已核定模拟文件后处理成功即自动发布；正式接入真实企业制度前启用双人审批（`待审批 → 获准发布`）流转。
- **保留期试点默认初值（待企业试点签署确认）**：问答会话正文 30 天、结构化运行日志 30 天、元数据审计 180 天；文档撤下后 24 小时内清理在线原件与派生切片，备份随 30 天轮替周期自然过期；被替换的历史版本默认保留 30 天。支持法务冻结开关：被冻结作用域的文档与会话自动跳过自动清理任务，直至冻结解除。审计表禁止普通应用角色更新或删除；管理写操作与成功审计同事务提交，认证失败与越权拦截独立写入安全事件流。

---

## 9. 部署拓扑、可观测性、分层灾备与发布规范

### 9.1 Windows 11 + WSL2 开发与试点拓扑

- **本地开发硬规范**：在 Windows 11 + Docker Desktop 环境下，**所有源码目录、Git 仓库与 Docker 持久化卷必须放在 WSL2 Linux 文件系统内**（严禁放在 `/mnt/c/` 等 NTFS 挂载路径下运行），避免容器读写延迟与权限异常。
- **开发 Compose 服务清单**：固定包含 `frontend`、`backend`（FastAPI）、`worker`、`postgres`（PostgreSQL 16+ 与 pgvector）、`minio`（启动自动初始化私有版本化存储桶）。配合内置 `FakeProvider`（可模拟正常引用、慢响应、超时、限流与恶意幻觉输出）和 `automind seed --demo` 命令，实现无外网、零模型花费下 3 分钟拉起完整双租户环境并跑通全量测试。
- **试点生产拓扑**：Linux 容器宿主、同源 TLS 反向代理（仅暴露 `443` 网关端口）、至少 2 个无状态 `backend` 副本、可独立重启扩缩的 `worker` 进程、具备基础备份与连续 WAL 归档的 PostgreSQL、启用版本控制与隔离的 MinIO/S3 对象存储、受控模型出站出口代理。

### 9.2 可观测性与 SLO 告警标准

请求 `X-Request-ID`、任务 `job_id`、构建 `build_id` 与模型调用号全链路透传。日志严格脱敏（仅记录资源 UUID、状态、耗时、模型修订与 token 用量，严禁打印凭证明文或文档全文），Prometheus 指标标签仅使用路由模板、阶段、模型类别与错误码，**禁止使用 `tenant_id`、文件名等高基数标签**。

| 观测维度 | 试点验证目标与触发告警条件 | 值班角色与标准化处置动作 |
|---|---|---|
| 在线服务可用性 | 月度授权有效问答返回 200（含合理拒答）占比 ≥ 99.5%；独立监测拒答率防止异常掩盖。5 分钟窗口失败率 > 5%（且样本 ≥ 20）告警 | 应用值班：按 `request_id` 关联 trace，快速区分 DB 连接池、检索还是外发模型故障 |
| 端到端与分阶段延迟 | 普通列表接口 P95 ≤ 500 ms；完整问答 P95 ≤ 12 s（需拆解记录词项/向量检索、重排、生成三段耗时） | 后端负责人：检查慢 SQL 索引命中率、模型网关延迟与连接池等待队列 |
| 离线导入与任务积压 | 跟踪最老 `queued` 任务等待时间、租约接管次数、失败率。最老待处理任务 > 10 分钟持续 5 分钟触发告警 | Worker 值班：核查进程池健康度、MinIO 连通性、Embedding 限流及 `error_code` 分布 |
| 安全边界与成本异常 | 跟踪归档延迟、清理超期、模型账单 `unknown` 比例、外发拦截与认证暴破告警；**发现任何越权内容可见立即升级最高告警** | 平台与数据负责人：立即禁用涉事模型 `profile` 或冻结相关作用域入口，保全审计现场 |

### 9.3 分层备份恢复机制（Stage 1 基线 vs Stage 2 增强）

试点阶段设定的验证目标为 **RPO ≤ 15 分钟、RTO ≤ 4 小时**（须经演练取得实测值后再放行上线）。为确保工程可维护性，灾备方案按阶段明确边界：

- **Stage 1（首期试点恢复基线 — 简单、确定、可演练）**：
  1. **基础设施准备**：PostgreSQL 定时全量基础备份 + 连续 WAL 归档（独立故障域存储）；MinIO/S3 开启 Bucket Versioning 与对象锁/保留策略；安全导出版本化配置清单与密钥索引（不含明文密钥的索引模板，密钥本身存于独立保险库）。
  2. **四步标准联合恢复演练（放行前及每季度隔离演练）**：
     - **定界**：记录故障时刻，切断外部流量与 Worker 进程，对齐 PostgreSQL WAL 时间点与对象存储版本快照。
     - **恢复与核对**：基于备份 + WAL 恢复数据库至目标时刻；校验 `document_versions` 与 `documents.published_version_id` 关联的 `storage_key` 在对象存储中真实可读且 SHA-256 一致，验证 RLS 生效。
     - **防撤权倒退强制措施（核心）**：**恢复后立刻执行全库 `TRUNCATE auth_sessions` 强制作废所有历史刷新会话**，要求全员重新登录/重走 IdP 鉴权；人工/脚本比对外部独立保存的“已撤权/删除操作日志（安全变更台账）”重新应用删除与撤权，**确认全部核对无误前保持业务入口冻结**。
     - **解冻与冒烟**：重置过期任务租约重新调度，依次验证双租户隔离、问答、引用回看及撤下拦截冒烟测试，记录实测 RPO/RTO 报告。
- **Stage 2（企业生产高可用增强）**：引入跨故障域单调序号撤权 Outbox 异步复制通道及复制水位实时告警，支持灾后自动重放恢复点后的撤权与删除事件；升级跨可用区 PostgreSQL 高可用集群与无网解析器独立节点池。

### 9.4 零停机迁移与发布回退

所有 Schema 变更遵循 **Expand（扩充兼容列/新表） → Backfill（可重跑分批回填） → Switch（应用切读/写） → Observe（观察窗口） → Contract（下个版本收缩废弃列）**。同一时间仅允许一个迁移容器持有迁移锁。上线采用先在单个试点项目切流观察错误率、P95 延迟与引用准确率，异常即撤销配置或回滚镜像版本（保留观察窗内旧版应用读写数据库兼容性）。

---

## 10. 可重复自动化验收体系与企业放行标准

验收统一使用仓库内固化随机种子的模拟数据集启动器（`automind seed --demo`）：构建 **2 个模拟车企租户（A/B）、每租户 2 个项目、不同项目中存在同名但交割规则相反的文档、同项目下至少 2 名独立分析员**。所有对外汇报均使用模拟数据，评测仓固化数据集版本、原件哈希、标准证据 ID、模型/Prompt/词典版本哈希及逐题详单。

| 验收维度 | 核心测试用例与量化通过条件（阻断放行门槛） |
|---|---|
| 1. 隔离与即时撤权 | 覆盖 API 直连、游标分页、向量/词项双路候选、模型出站拦截、历史会话与文件片段读取；**跨租户/跨项目命中数为 0，同项目跨会话读取数为 0**。专项测试：**慢模型生成期间撤权用户**，验证结果落库与响应下发被二次鉴权 100% 拦截；CI 全库 `pg_tables` RLS 断言 100% 通过。 |
| 2. 发布原子性与并发 | 连续上传 v2/v3 并人为制造 v2 晚完成；v3 故意失败时 v1 始终可查；v3 成功后检索只命中 v3。模拟 Worker 崩溃、租约过期、DB 事务回滚、并发删除与重复幂等键，验证无双发布、无脏切片、无 `40P01` 死锁。 |
| 3. 混合检索与汽车问答 | 调参集与冻结验收集物理隔离。冻结集 ≥ 50 题（≥ 40 道可答题含跨页表格、车型编号如 `AM-X7`、`2026款`、多轮追问、版本更新；≥ 10 道无答案及多文档冲突题）。目标：**Recall@5 ≥ 0.80**、可答题业务要点正确率 **≥ 80%**、无答案/冲突拒答准确率 **≥ 90%**。 |
| 4. 引用真实与撤下遮蔽 | 有效文档回答返回的所有引用均能由授权用户 100% 打开准确版本、章节与页码（跨页表格带表头可验证）；业务复核人核验关键断言有原文支撑；管理员撤下手册后，重问拒答且旧聊天答复隐藏（`source_withdrawn`），追问不引用被撤下历史；已替换 30 天内历史版本仅授权用户可回看。 |
| 5. 安全与解析健壮性 | **专项验证 Prompt Injection**（文档正文及用户问题内嵌系统越权指令、套取提示词、伪造引用编号）0 穿透；**上传纯图片扫描 PDF** 正确拦截并返回 `SCANNED_PDF_UNSUPPORTED`；验证大小超限、伪造后缀魔数及恶意 ZIP 炸弹全部拦截。 |
| 6. 四类模型与跨维度 | DeepSeek、Qwen、Ollama、OpenAI 兼容及 `FakeProvider` 均跑通契约桩（超时、限流、非合法 JSON、能力不匹配）；每个真实启用端点跑合成数据探针；验证**切换 chat 模型不重建索引**、**跨维度切换 Embedding（如 1024 → 1536）触发代次影子重建并成功回滚**。 |
| 7. 试点负载与成本 | 基线：2 租户、4 项目、10 万切片、20 在线并发用户 + 2 导入 Worker；混合比例 70% 列表/详情 + 30% 问答，同时后台持续导入文档。预热 5 分钟、计量 30 分钟，实测记录吞吐、端到端 P95（目标 ≤ 12 s）、错误率与每百问平均 token/费用；另用固定延迟桩剔除外部模型波动验证本地开销。 |
| 8. 升级回退与灾备演练 | Staging 环境用上一版本快照完成迁移升级与镜像回退；隔离环境完成 §9.3 Stage 1 四步联合恢复演练，归档实际 RPO/RTO、会话清空重登验证、撤权台账重放及业务冒烟结果。 |

**端到端业务验收剧本**：A 租户操作员上传《模拟拍卖交割手册》v1，分析员提问成交后核验角色并打开引用页码；操作员上传含跨页材料表的 v2，分析员再次提问命中 v2 新岗位与表内材料要求（同时可回看旧回答关联的 v1 历史版本片段）；B 租户同名文档写入相反要求，检索与送入模型证据完全隔离；A 租户管理员撤下该手册后，再次提问触发拒答，旧会话对应回答立即遮蔽为“来源已撤下”；随后移除 A 分析员成员身份，其在途及下一请求立即失权。全流程经 `request_id` 与审计台账完整追溯。

---

## 11. 里程碑开发顺序、配置回归闭环与二期扩展预留

### 11.1 依赖驱动里程碑（前序门禁决定后序开工）

| 序号 | 责任角色与核心开发范围 | 前置依赖 | 强制合并与验收门槛（Definition of Done） |
|---|---|---|---|
| **M0** | **技术负责人**：Monorepo 骨架、依赖锁、WSL2+Compose（含 PG+pgvector+**MinIO**）、CI（`import-linter`、OpenAPI Diff、Lint）、`FakeProvider`、演示数据 CLI | 本设计基线 | 全新 Windows 11(WSL2) 按 README 3 分钟启动；`automind seed --demo` 成功灌入数据；合成探针通畅 |
| **M1** | **后端/安全**：核心表迁移、`user_identities`、认证/CSRF/轮转、成员与护航逻辑、双模板强制 RLS、`ScopedUnitOfWork`、审计与受限清理函数 | M0 | **核心闭环**：登录 → 选项目 → 访问授权元数据 → 撤权 → 下一请求立即失权；CI `pg_tables` 全库 RLS 断言 100% 通过 |
| **M2** | **后端/数据**：`ObjectStorage`(MinIO)、流式校验、`MalwareScanner` 接口、插件化表格解析与扫描件拦截、租约/子进程池、全局锁序原子发布与撤下清理 | M1 | 先用固定向量桩跑通导入；并发上传 v2/v3 乱序、崩溃接管、死锁压测、`SCANNED_PDF_UNSUPPORTED` 与撤下用例全部通过 |
| **M3** | **模型/检索**：四类模型适配、外发策略、去热点配额、汽车词典分词、双路检索+RRF、轻量 Query Rewrite、Prompt Injection 防护、代次重建与评测脚本 | M1；整合 M2 | 契约桩全通；跨维度（如 1024→1536）影子重建及回滚通过；50 题冻结集跑出基线 Recall@5、正确率、拒答率与注入防护报告 |
| **M4** | **应用/前端**：OpenAPI 生成 TS 客户端、登录与作用域清理、工作台、版本/状态分离文档页、问答与引用抽屉、模型与成员/审计管理页 | M1；整合 M2/M3 | 浏览器 Playwright 走通 §10 完整业务验收剧本；API/TS 零差异；失败态、降级态、拒答与撤下遮蔽展示正确 |
| **M5** | **质量/运维及业务负责人**：20 并发/10 万切片压测、Staging 升级回退、Stage 1 联合恢复演练、值班告警配置与业务交接 | M2–M4 | 产出实测性能/成本报告、实测 RPO/RTO 演练记录、运维 Runbook 与风险签署表，完成试点放行评审 |

### 11.2 配置与 Prompt 资产化迭代机制

为保障后续持续优化 RAG 效果不回退，仓库内将**系统 Prompt 模板、切片器参数、汽车领域分词词典与停用词表**统一收口为声明式配置文件，每次发布自动计算 `pipeline_version` 与 `prompt_version` 哈希并随 `messages` 与评测结果归档。任何检索策略或 Prompt 调整 PR，必须在 CI 或预发环境针对 50 题冻结集跑出指标 Diff 对比报告，确认未损伤已有高优题型与安全拒答率方可合并。

### 11.3 面向二期（OCR / Text2SQL / Agent）的零成本接口预留

首期严守 RAG 边界绝不提前偷跑二期功能，但通过以下四处轻量化设计避免二期重构：

| 二期模块 | 首期预留载体（零额外开发负担） | 二期正式立项准入前置条件 |
|---|---|---|
| **OCR（票据/扫描件）** | `DocumentParser` Protocol 按 MIME/文本密度路由；扫描 PDF 已可识别并返回 `SCANNED_PDF_UNSUPPORTED` | 具备脱敏汽车票据集、字段级金标准（金额/日期/VIN 准确率）与人工低置信度复核队列设计 |
| **Text2SQL（数据分析）** | `conversations.session_type` 预留会话类型扩展；`ScopedUnitOfWork` 与只读权限模型天然隔离 | 独立只读业务分析视图、字段目录白名单、SQL AST 安全拦截器、行数/超时预算与结果正确性评测集 |
| **Agent（多工具调度）** | `usage_ledger`（操作类型可扩展）、`audit_events` 与标准化模型网关均可直接复用 | 按用户身份传递的工具权限契约、有副作用动作的二次人工审批流及工具执行审计沙箱 |
| **SSE 流式与高可用** | 前端消息状态机及 §6.5 预留的 `status/delta/final/retract` 流式事件规范；`Stage 2` 灾备边界 | 完成 Stage 1 真实试点负载基线采集与业务方 SLA 签署 |

### 11.4 交付交接与企业准入签署清单

每次版本发布归档：镜像摘要、Alembic 迁移版本号、配置/Prompt 版本哈希、回归评测报告、已知问题列表、值班手册与上一可回退基线版本。开发阶段采用本基线模拟数据与默认参数即可推进；**在接入任何真实企业数据前，必须单独完成企业数据准入签署**：
- **业务负责人**：确认服务时段、容量预期、制度双人审批流开关及正式保留期。
- **安全负责人**：确认企业 IdP 接入方案（OIDC/企微/钉钉）、数据分类与外部供应商处理地域许可、凭证托管与定期轮换责任人。
- **运维负责人**：确认部署故障域、预算告警阈值、值班接收渠道及实测 RPO/RTO 接受度。
