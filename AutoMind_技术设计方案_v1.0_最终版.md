# AutoMind 企业级汽车业务智能助手 · 技术设计方案 v1.0（最终冻结版）

**定稿日期** 2026-12-06　｜　**基线状态** 工程冻结实施基线（Frozen Executable Baseline）　｜　**前版依据** v0.4 及技术评审勘误

AutoMind 面向汽车业务团队交付一套按租户与项目严格隔离的企业级知识库问答系统。首期聚焦“文档上传与不可变版本发布 → 混合检索与带证据问答 → 撤权即时生效与审计追溯”完整闭环，采用完全模拟汽车业务资料、Windows 11（支持 D 盘直接开工或 WSL2 Linux 文件系统）+ Docker Desktop、Vue 3 + TypeScript + Element Plus、FastAPI、PostgreSQL + pgvector 与 **S3 兼容对象存储契约**，统一支持 DeepSeek、Qwen、Ollama、OpenAI 兼容 API 与离线 `FakeProvider`。

为控制交付风险与长期维护成本，本冻结版明确划分演进边界，且文中所有性能、容量、启动耗时、RPO/RTO 与评测指标均为**待实际部署测量验证的目标值**：
- **Stage 1（首期试点基线，M0–M5）**：覆盖多租户/项目硬隔离、强制 RLS、不可变版本与版本化 S3 删除、汽车表格结构化解析、中文混合检索与 Prompt Injection 纵深防护、硬预算短事务预留、普通 JSON 问答（含可控轻量改写）、WAL 时间点恢复与破坏性演练。
- **Stage 2（企业生产高可用与合规增强）**：覆盖跨故障域单调序号撤权 Outbox 自动回放、独立无网解析沙箱容器、SSE 核验后分阶段流式输出、企业 IdP（OIDC/企微/飞书/钉钉/AD）与 KMS/ClamAV 生产联动。
- **二期独立扩展项**：OCR、Text2SQL、Agent 各自另行立项并独立验收，首期仅在数据模型与 Protocol 上做零成本接口预留。

---

## 1. 定稿修订总览（v0.4 评审勘误全量合入）

| 序号 | 修订领域 | 定稿强制约束与修正要点 | 落点章节 |
|---|---|---|---|
| 1 | 存储契约去耦合 | 冻结 S3 兼容契约而非绑定 MinIO（社区版 `minio/minio` 已于 2026-04-25 归档）；本地采用支持 Versioning 的活跃镜像（如 RustFS/SeaweedFS/LocalStack S3 或固定摘要兼容镜像），写入持久化 `(storage_key, storage_version_id, checksum)` | §2.1, §4.2, §5.1, §9.1 |
| 2 | 启动与演示策略 | Windows D 盘可直接开工（PG 使用 Docker 命名卷；大量绑定挂载/热更新优先 WSL2）；首次构建与缓存后启动拆开计时；`automind seed` 在 M0 建 CLI 入口，种子数据随 M1–M3 渐进补齐 | §9.1, §11.1 |
| 3 | RLS 组合与审计 | 修正 PostgreSQL `PERMISSIVE` 策略 OR 合并陷阱，私有会话在同一读写策略写 `scope AND owner`（或用 `AS RESTRICTIVE`）；共享 `audit_events` 拆租户分支（`project_id IS NULL`）与项目分支；CI 校验标志位及实际运行角色可见/可写行 | §2.3, §3.4 |
| 4 | 受限函数与凭据 | `SECURITY DEFINER` 函数拥有角色声明列权限与适用策略确保 `FORCE RLS` 下可执行；`SET search_path = pg_catalog, public, pg_temp`，撤销 `PUBLIC` 执行权；Worker 写入在 DB 校验 `(job_id, lease_epoch, scope)` | §3.4, §5.3 |
| 5 | 候选键与三范围幂等 | 补齐 `(scope, document_id, id)` 等复合候选键；`messages`/`message_sources` 冗余 `owner_user_id` 通过复合外键保持一致；`idempotency_records` 分平台、租户、项目三范围建唯一键；重放仅存资源引用并二次鉴权 | §4.2, §7.2 |
| 6 | 业务元数据快照 | 引用显示名 `display_name`、`category`、`tags`、`effective_from`/`effective_to` 随 `document_versions` 保存不可变快照；检索过滤与引用头统一读取 `published_version` 快照；开始日晚于结束日返回 422 | §4.2, §5.2, §6.1 |
| 7 | 认领合并与异步口径 | 原子认领 SQL 同时覆盖到期 `queued` 与租约超时 `running`；扫描 PDF、恶意检测等异步失败经 `GET P/jobs/{job_id}` 返回 `error_code`，已返回 `202` 的上传不再改 `422`；明确解析子进程硬超时/OS 内存上限 | §5.3, §5.4, §7.2 |
| 8 | 锁序重跑与代次隔离 | 仅锁需修改的行并按稳定 ID 排序；`40P01`/`40001` 允许有界重跑**整个幂等数据库事务**（严禁重跑中重发外呼）；普通导入仅发布到活动代次，影子重建仅改影子 build 并在锁外增量构建 | §4.4, §5.5 |
| 9 | 跨维度向量上限 | `vector` HNSW 上限为 2000 维，按 `embedding_space_id` 隔离索引（1024/1536 可用 `vector` HNSW；3072 维须用经验证的 `halfvec` 表达式索引+原向量复排或精确扫描）；`CREATE INDEX CONCURRENTLY` 走非事务迁移并查 `indisvalid` | §4.3 |
| 10 | 硬预算、脱敏与 SSE | M3 默认采用按租户预算日余额行短事务预留上界 + 事务外调用 + `(request_id, call_seq)` 幂等结算 + 共享租约并发槽位；调优日志禁存原问题/改写文本；SSE 核验通过前只发无正文进度 | §4.2, §6.2, §6.5, §8.2 |
| 11 | Stage 1 台账证明 | 明确灾备独立台账责任人、末位序号/签收点、尾部缺失冻结重建规则；演练必含“备份后撤权/删档 + 故意丢失末条台账”验证 | §9.3, §10 |

---

## 2. 系统架构、目录边界与长期维护护栏

### 2.1 运行拓扑与存储契约

采用**前后端分离 + 模块化单体（Modular Monolith）**，API 与 Worker 共享同一版本化后端镜像，以独立进程部署。首期所有异步任务、并发槽位与预算状态统一持久化在 PostgreSQL，文档原件通过冻结的 **S3 兼容存储契约（开启 Bucket Versioning）** 读写。

> **S3 存储选型说明**：鉴于 `minio/minio` 社区仓库已于 2026-04-25 归档停止安全更新，本系统**严禁在协议或代码上绑定特定厂商 SDK**。本地开发选用支持标准 S3 Object Versioning 的活跃兼容镜像（如 RustFS、SeaweedFS、LocalStack S3 或固定 SHA-256 摘要的离线模拟镜像，并在 M0 跑通版本读写/删除冒烟）；企业试点必须选用有明确维护团队与安全更新责任的 S3 引擎，并在运维清单中登记镜像来源、版本、支持方与数据迁出路径。

```mermaid
flowchart TB
    User["业务用户与管理员浏览器"] --> Proxy["同源 TLS 反向代理 (Nginx/Caddy)"]
    Proxy -->|"静态资源"| Web["Vue 3 + TypeScript + Element Plus (OpenAPI Client)"]
    Proxy -->|"/api/v1/*"| API["FastAPI API 进程 (ScopedUnitOfWork + Auth/RLS)"]
    API -->|"业务读写与队列"| PG["PostgreSQL + pgvector (强制 RLS + GIN + HNSW/halfvec)"]
    API -->|"流式隔离上传/读取"| S3["S3 兼容对象存储 (强制 Bucket Versioning 私有桶)"]
    API -->|"受控出站/外发策略"| GW["Model Gateway (DeepSeek / Qwen / Ollama / OpenAI / Fake)"]
    Worker["独立 Worker 进程 (SKIP LOCKED + 子进程解析)"] -->|"认领/写切片/结算"| PG
    Worker -->|"按 VersionId 读写删"| S3
    Worker -->|"受控批量向量化"| GW
```

### 2.2 模块职责与允许依赖矩阵

| 模块与建议目录 | 拥有的数据、契约与核心职责 | 允许的依赖 |
|---|---|---|
| `backend/app/identity`、`access` | 账户、外部身份源、会话族、平台角色、租户/项目成员及权限动作判定 | Repository、时钟、密码与密钥接口 |
| `backend/app/knowledge`、`ingestion` | 知识库、文档、不可变版本快照、构建批次、处理/清理任务、切片读取与 S3 存储适配 | `access`、`ObjectStorage`、`MalwareScanner`、`DocumentParser`、`model_gateway` |
| `backend/app/retrieval`、`qa` | 汽车分词、混合检索、RRF、轻量 Query Rewrite、Prompt Injection 防护、会话与消息 | `knowledge` 只读查询接口、`access`、`model_gateway` |
| `backend/app/model_gateway` | 四类模型适配、`FakeProvider`、外发策略校验、共享并发槽位、硬预算预留/结算 | 凭证解析器、受控 HTTP 客户端 |
| `backend/app/audit`、`ops` | 双分支审计事件、独立安全台账接口、数据清理、脱敏日志、Prometheus 指标 | 应用服务脱敏事件、受限清理通道 |
| `backend/app/api/v1`、`worker` | 请求/任务解析、开启 `ScopedUnitOfWork`、调用用例、错误映射与心跳维护 | 不得直接拼写业务 SQL 或直接调用模型 SDK |
| `frontend/src/features`、`api/generated` | 页面组件、Pinia 作用域状态、表单校验；TypeScript 类型与客户端全自动生成 | 仅通过统一 Axios/OpenAPI 客户端访问服务 |

### 2.3 长期维护的四道自动化护栏（CI 门禁）

1. **后端模块边界门禁（`import-linter`）**：禁止 `qa`/`retrieval` 导入 `knowledge`/`ingestion` 的 ORM 模型或 Repository；禁止任何业务模块绕过 `model_gateway` 直接调用供应商 SDK 或原生 `httpx` 发往外部模型端点；禁止 `api/v1` 绕过 `service` 直接操作数据库会话。
2. **数据库 RLS 标志与实际运行角色行为双断言**：Pytest 启动真实 PostgreSQL 校验除显式白名单外所有表均开启 `relrowsecurity = true AND relforcerowsecurity = true`；同时使用真实运行角色 `automind_api` / `automind_worker` 测试**可见行与可写行**，必须覆盖：空上下文、同项目双分析员（会话互不可见）、无项目身份的租户管理员（可查租户审计不可查项目正文）及撤权拦截。
3. **前后端契约零漂移**：由 FastAPI Pydantic 导出 `openapi.json`，CI 执行 TS 客户端生成并校验 `git diff --exit-code`。
4. **文档与资产版本化规范**：在仓库 `docs/` 维护拆分设计文档与 `docs/adr/` 架构决策；将 Prompt 模板、切片器参数、汽车分词词典与评测集纳入版本化哈希管理，迁移、契约与评测随代码同批变更。

---

## 3. 身份认证、权限矩阵与纵深隔离边界

### 3.1 账户、外部身份源与跨租户红线

- **账户与身份源解耦**：拆分全局账户表 `users` 与身份凭证表 `user_identities(user_id, provider, issuer, subject, password_hash, status)`。登录前允许通过**限流且不泄露枚举信息的受限身份查找接口**解析对应账户及身份源；租户成员管理接口仅关联平台内已有身份。
- **跨租户身份隔离铁律**：一个自然人账户可加入多个租户。**租户所有者或租户管理员只能管理本租户内的 `tenant_memberships`，严禁修改全局 `users.status`**；同样，Stage 2 租户级 IdP 传来的离职事件也**仅能撤销该租户及下属项目的成员授权**，不得影响用户在其他租户的权益。全局 `users.status` 停用仅限 `platform_admin` 或平台级统一身份源执行。
- **首期引导**：通过受审计的引导 CLI（`automind bootstrap-admin`、`automind seed`）或 `platform_admin` 接口初始化租户与账号，普通业务接口禁止授予平台级角色。

### 3.2 细粒度权限矩阵

| 动作与能力 | 允许主体 | 附加约束与前置核验 |
|---|---|---|
| 平台级账号创建、全局启停、模型目录配置、探针测试 | `platform_admin` | 探测仅用固定合成文本；**无隐式读取任何租户业务正文或列表权限** |
| 创建项目、管理租户成员、任免项目管理员 | `tenant_owner`、`tenant_admin` | 仅 `tenant_owner` 可任免 `owner`/`admin`；锁租户行串行核查，禁删/禁降最后一名有效 `tenant_owner`；不可改全局 `users.status` |
| 管理项目普通成员（`analyst`/`operator`/`auditor`） | `tenant_owner`、`tenant_admin`、`project_admin` | 目标用户必须先为本租户 `active` 成员；`project_admin` 不可越级任免 |
| 列出授权租户、项目元数据与租户汇总用量 | 对应租户或项目有效成员 | 窄接口仅返回授权范围；租户汇总用量经受限聚合接口返回，不暴露项目明细 |
| 建知识库、配置项目模型、撤下文档、触发索引重建 | `project_admin` | 模型与空间必须在租户许可清单内；关联模型维度受空间约束 |
| 上传文档、追加新版、失败重试、查看任务状态 | `project_admin`、`operator` | 每次核验 `tenant -> project -> kb -> document` 父子归属 |
| 发起问答、读取/管理个人会话、查看有效引用片段 | `project_admin`、`analyst` | 会话绑定 `(scope, kb_id, owner_user_id)`；同项目成员会话严格私有，严禁代读 |
| 查看文档列表、版本历史及可用来源状态 | `project_admin`、`analyst`、`operator`、`auditor` | 正文碎片下载仅限有效版本或保留期内的授权历史版本 |
| 查看审计日志 | `tenant_owner`/`tenant_admin`（租户分支）；`project_admin`/`auditor`（项目分支） | 默认仅返回脱敏元数据；查看审计自身写入审计事件 |

### 3.3 认证、会话安全与即时撤权

- **密码与限速**：本地密码采用 Argon2id；登录按 `IP + email_norm` 限速，连续失败锁定并返回 `403 ACCOUNT_LOCKED`。
- **双令牌与防复用**：
  - Access Token：15 分钟 JWT，前端内存（Pinia）保存，Header 含 `kid` 支持密钥平滑轮换；Payload 含 `sub`、`sid`、`iss`、`aud`、`exp`、`jti`。
  - Refresh Token：7 天随机不透明令牌，DB 仅存哈希与 `family_id`，经 `HttpOnly` + `Secure` + `SameSite` Cookie 下发；刷新/登出必须核验 `Origin` 与 `X-CSRF-Token`。
  - 每次刷新作废旧值；发现已轮转令牌被重放立即吊销整个 `family_id` 并记安全告警；前端刷新使用单并发 Promise 锁。
- **零信任实时鉴权**：每次受保护请求在验证签名后，都在数据库事务内实时核验**服务端会话未撤销、全局账户启用、租户启用且成员有效、项目启用且成员有效**。登出或撤权后下一请求（含慢模型请求返回后落库前）立即失权。

### 3.4 PostgreSQL 强制 RLS 组合规则与受限通道

1. **运行角色与显式事务**：`automind_migrator`（建表迁移用，运行时禁用）与 `automind_api`/`automind_worker`（非表所有者、无 `BYPASSRLS`）彻底分离。所有业务访问必须经过 `ScopedUnitOfWork` 显式开启事务并在事务首部执行局部设置（禁止隐式事务）：
   ```sql
   SELECT set_config('app.user_id', :user_id, true),
          set_config('app.tenant_id', :tenant_id, true),
          set_config('app.project_id', :project_id, true);
   ```
2. **修正 `PERMISSIVE` 策略 OR 合并陷阱**：PostgreSQL 默认的 `PERMISSIVE` 策略之间按 **OR** 合并，切忌拆分成两条独立的 permissive 策略导致绕过。
   - **私有会话/消息/来源**：**必须在同一条读写策略中同时写明范围 AND 本人**（或配合 `AS RESTRICTIVE` 策略强约束）：
     ```sql
     CREATE POLICY p_conversations_owner_scope ON conversations
       FOR ALL TO automind_api
       USING (
         tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
         AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
         AND owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
       )
       WITH CHECK (...);
     ```
   - **双分支共享审计表（`audit_events`）**：一条分支策略要求相同 `tenant_id`、具备租户审计权限标记且 `project_id IS NULL`；另一条分支策略要求相同 `tenant_id`、`project_id` 且具备项目审计权限标记，彻底避免跨分支泄露。
   - **全局身份/凭证表**：`users`、`user_identities`、`auth_sessions`、`platform_roles` 逐表声明专用最小访问策略或受限查找函数，禁止无条件开放读取。
   - **租户聚合用量**：租户管理视图查询月/日用量汇总走受限聚合接口或专用视图，不直接下放跨项目明文明细。
3. **受限 `SECURITY DEFINER` 函数安全规范**：
   - 任务认领函数 `app_claim_next_job` 与受限清理函数 `app_execute_purge_batch` 必须显式为函数拥有角色声明所需列权限与适用 RLS 策略（确保在表启用 `FORCE ROW LEVEL SECURITY` 下函数仍可正常执行指定逻辑）。
   - 函数定义强制声明 `SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp`（固定可信 schema 并将 `pg_temp` 放末尾），函数体内所有表名/视图名使用限定对象名（如 `public.document_processing_jobs`）。
   - 同一迁移事务内执行 `REVOKE ALL ON FUNCTION ... FROM PUBLIC`，仅向 `automind_worker`（或对应清理角色）授予 `EXECUTE`；清理函数**严禁查询或返回任何文本 `content` 或 `excerpt`**。
   - 认领后 Worker 对目标切片/构建的普通写入事务，除了设上下文外，必须在数据库条件内原子核验 `(job_id, lease_epoch, tenant_id, project_id)` 与有效租约，**项目 ID 绝不能单独充当任务写凭证**。

---

## 4. 数据模型、跨维度向量索引与锁策略

### 4.1 核心实体关系图

```mermaid
erDiagram
    USERS ||--o{ USER_IDENTITIES : authenticates_via
    USERS ||--o{ AUTH_SESSIONS : holds
    USERS ||--o{ TENANT_MEMBERSHIPS : joins
    TENANTS ||--o{ TENANT_MEMBERSHIPS : has
    TENANTS ||--o{ PROJECTS : owns
    TENANTS ||--o{ TENANT_DAILY_BUDGETS : limits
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

主键统一 `UUID`；时间字段统一 `TIMESTAMPTZ` 并输出 UTC ISO 8601；并发修改资源均含整型 `revision`（ETag 乐观锁）。`scope` 代表物理两列 `(tenant_id, project_id)`。

| 表名 | 核心字段与结构规格 | 复合候选键、复合外键与关键约束 |
|---|---|---|
| `users` / `user_identities` / `auth_sessions` / `platform_roles` | `users(id, email_norm, username, status, created_at)`；`user_identities(id, user_id, provider, issuer, subject, password_hash, status)`；`auth_sessions(id, user_id, family_id, token_hash, expires_at, revoked_at)`；`platform_roles(user_id, role, granted_by, granted_at)` | `UNIQUE(email_norm)`；`UNIQUE(provider, issuer, subject)`；`UNIQUE(token_hash)` |
| `tenants` / `tenant_memberships` | `tenants(id, slug, name, status, revision, created_at)`；`tenant_memberships(id, tenant_id, user_id, role, status, revision)` | `UNIQUE(slug)`；`UNIQUE(tenant_id, user_id)`；CHECK 角色枚举 |
| `projects` / `project_memberships` | `projects(id, tenant_id, name, description, status, revision, created_at)`；`project_memberships(id, scope, user_id, role, status, revision)` | `UNIQUE(tenant_id, id)`；`UNIQUE(scope, user_id)`；复合外键 `(tenant_id, user_id)` 连 `tenant_memberships` |
| `model_profiles` / `tenant_model_grants` / `project_ai_settings` | `model_profiles(id, provider, model_revision, model_type, endpoint_class, base_url, credential_ref, capabilities, embedding_dimension, supports_hard_budget, data_region, enabled)`；`tenant_model_grants(tenant_id, profile_id, allowed_data_class, enabled)`；`project_ai_settings(scope, chat_profile_id, reranker_profile_id, revision)` | `tenant_model_grants` 主键 `(tenant_id, profile_id)`；外键校验项目所选模型在租户授权清单内 |
| `embedding_spaces` / `knowledge_bases` / `index_generations` | `embedding_spaces(id, model_profile_id, model_revision, dimension, distance_metric, preprocess_signature)`；`knowledge_bases(id, scope, name, description, active_generation_id, status, revision, created_at)`；`index_generations(id, scope, kb_id, embedding_space_id, tokenizer_version, chunker_config_hash, status, watermark_at, created_at)` | `embedding_spaces` 设 `UNIQUE(id, dimension)`；`knowledge_bases` 设 `UNIQUE(scope, id)`；`index_generations` 设复合候选键 `UNIQUE(scope, kb_id, id)`；`active_generation_id` 经 `DEFERRABLE INITIALLY DEFERRED` 复合外键 `(scope, id, active_generation_id)` 指回同库代次 |
| `documents` | `id, scope, kb_id, lifecycle, desired_version_id, published_version_id, withdrawn_at, revision, created_at` | `UNIQUE(scope, id)`；`desired_version_id` 与 `published_version_id` 经 `DEFERRABLE` 复合外键 `(scope, id, *_version_id)` 指回自身版本；`lifecycle` 取 `active`/`withdrawn` |
| `document_versions` | `id, scope, document_id, version_no, display_name, category, tags JSONB, effective_from DATE, effective_to DATE, storage_key, storage_version_id, checksum_sha256, size_bytes, mime_type, uploader_id, status, replaced_at, purge_after, created_at` | **复合候选键 `UNIQUE(scope, document_id, id)`**；`UNIQUE(scope, document_id, version_no)`；`UNIQUE(storage_key, storage_version_id)`；CHECK `(effective_from IS NULL OR effective_to IS NULL OR effective_from <= effective_to)`；GIN(`tags`)；**业务元数据（显示名/分类/标签/生效日）全部以版本快照不可变保存，检索与引用只读 `published_version`** |
| `document_builds` / `document_chunks` | `document_builds(id, scope, kb_id, version_id, generation_id, status, is_selected, chunk_count, error_code, created_at, finished_at)`；`document_chunks(id, scope, kb_id, build_id, chunk_index, content, token_count, content_tsv, embedding, embedding_dimension, embedding_space_id, page_start, page_end, section_path)` | 局部唯一索引保每 `(version_id, generation_id)` 至多一个 `is_selected = true` 的就绪 build；`UNIQUE(build_id, chunk_index)`；`CHECK (vector_dims(embedding) = embedding_dimension)`；复合外键 `(embedding_space_id, embedding_dimension)` 绑定 `embedding_spaces(id, dimension)`；`content_tsv` 建 GIN 索引 |
| `document_processing_jobs` | `id, scope, kb_id, document_id, version_id, generation_id, build_id, parent_job_id, task_type, status, attempts, max_attempts, next_run_at, lease_until, lease_epoch, error_code, created_at` | `task_type` 可扩展（`ingest_version` / `rebuild_kb` / `rebuild_version`）；部分唯一索引确保同版本/代次/任务类型至多一条非终态任务；索引 `(status, next_run_at)` |
| `conversations` / `messages` / `message_sources` | `conversations(id, scope, session_type, kb_id, owner_user_id, title, created_at, updated_at)`；`messages(id, scope, conversation_id, owner_user_id, role, status, content, rewrite_dependency_message_ids UUID[], model_revision, prompt_version, retrieval_config_hash, created_at)`；`message_sources(id, scope, conversation_id, owner_user_id, message_id, document_id, version_id, chunk_id, version_no, page_start, page_end, section_path, excerpt, source_state)` | `conversations` 设 `UNIQUE(scope, owner_user_id, id)`，确保 `messages` 与 `message_sources` 的冗余 `owner_user_id` 和上级通过复合外键强制一致；`session_type` 默认 `kb_rag`；`messages.status` 取 `active`/`source_withdrawn`；`message_sources.source_state` 取 `active`/`superseded`/`withdrawn`/`expired` |
| `idempotency_records` | `id, scope_level, tenant_id, project_id, actor_id, operation, resource_key, idempotency_key, request_hash, state, status_code, resource_ref_type, resource_ref_id, expires_at` | **分三范围建立唯一局部索引**：平台级（`tenant_id IS NULL AND project_id IS NULL`）、租户级（`tenant_id IS NOT NULL AND project_id IS NULL`）、项目级（`tenant_id IS NOT NULL AND project_id IS NOT NULL`），避免 `NULL` 导致唯一约束失效；仅缓存资源引用，重放时二次鉴权 |
| `tenant_daily_budgets` / `model_call_records` / `usage_ledger_events` / `concurrency_slots` | `tenant_daily_budgets(tenant_id, budget_date, limit_tokens, reserved_tokens, spent_tokens, limit_cost_micro, reserved_cost_micro, spent_cost_micro)`；`model_call_records(id, tenant_id, project_id, request_id, call_seq, profile_id, status, reserved_tokens, reserved_cost_micro, settled_tokens, settled_cost_micro, updated_at)`；`usage_ledger_events(id, call_record_id, event_seq, event_type, delta_tokens, delta_cost_micro, created_at)`；`concurrency_slots(tenant_id, pool_type, slot_no, holder_id, lease_until)` | 预算按 `(tenant_id, budget_date)` 唯一；`model_call_records` 按 `(tenant_id, project_id, request_id, call_seq)` 唯一；`usage_ledger_events` 按 `(call_record_id, event_seq)` 唯一追加，防重复回调扣款；槽位按 `(tenant_id, pool_type, slot_no)` 固定池大小与租约控制 |
| `audit_events` / `purge_tasks` | `audit_events(id, tenant_id, project_id, actor_id, action, resource_type, resource_id, result, request_id, metadata_json, created_at)`；`purge_tasks(id, tenant_id, project_id, target_type, target_id, storage_key, storage_version_id, run_after, status, attempts, last_error)` | `audit_events` 仅允许 `INSERT`/`SELECT`；`purge_tasks` 持久化精确 `storage_version_id` |

### 4.3 跨维度向量索引策略（遵循 pgvector 2000 维限制）

pgvector 对原生 `vector` 类型的 HNSW 索引存在 **2000 维硬上限**。系统按 **`embedding_space_id` 隔离索引**（同维度不同模型不混用），并根据维度选型经过实测验证的索引方案：

```sql
-- 示例 A：1024 / 1536 维空间（<= 2000 维），使用原生 vector 部分表达式 HNSW 索引
-- 必须在 Alembic 非事务迁移步骤中执行（autocommit_block），创建后检查 pg_index.indisvalid
CREATE INDEX CONCURRENTLY idx_chunks_hnsw_space_xxx_1024
  ON document_chunks USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
  WHERE embedding_space_id = '00000000-0000-0000-0000-000000000101'
    AND embedding_dimension = 1024;

-- 示例 B：3072 维空间（> 2000 维），不可直接建 vector HNSW，须采用经验证的 halfvec 表达式索引 + 原向量复排（或小库精确扫描）
CREATE INDEX CONCURRENTLY idx_chunks_halfvec_space_yyy_3072
  ON document_chunks USING hnsw ((embedding::halfvec(3072)) halfvec_cosine_ops)
  WHERE embedding_space_id = '00000000-0000-0000-0000-000000000201'
    AND embedding_dimension = 3072;
```

**工程约束**：
- **受控查询模板白名单**：只有通过 `EXPLAIN (ANALYZE, BUFFERS)`（使用实际异步驱动的预编译语句与窄项目分布测试）验证的查询模板才允许注册上线，且 WHERE 条件和 ORDER BY 距离表达式必须与目标部分索引完全匹配。
- **小规模与可用性保护**：切片总量较小的项目可直接走精确顺序扫描避免额外索引开销；通过并发迁移新建索引时，若失败必须检查并清理无效索引（`indisvalid = false`）再重试，**索引未就绪前严禁将仅依赖该检索路径的模型 profile 置为可用**。

### 4.4 锁粒度、稳定排序与死锁重跑规范

1. **最小行锁与拓扑序**：仅锁定当前事务实际要修改的行；同一张表内需要锁定多行时（如批量重建核验多个 `documents`），**按主键 `id` 升序稳定排序加锁**；跨表锁定严格遵守唯一拓扑序：
   `tenants` → `projects` → `knowledge_bases` → `index_generations` → `documents` → `document_versions` → `document_processing_jobs`
2. **可重跑幂等事务**：对 PostgreSQL 瞬时并发冲突码 `40P01`（死锁检测）与 `40001`（序列化失败），允许应用服务层进行**有界（如最多 3 次带抖动）重跑整个幂等数据库事务**；**严禁在重跑循环中重发任何外部 HTTP 模型调用或对象存储写操作**。

---

## 5. 导入、任务接管、发布与版本化删除状态机

### 5.1 版本化 S3 接收、校验与恶意扫描

- **精确版本化持久化**：`ObjectStorage.put_object` 必须返回三元组 `(storage_key, storage_version_id, checksum_sha256)` 并原子写入 `document_versions`。后续读取原件、删除清理与灾后恢复均**显式传递 `storage_version_id`**，绝不执行不带版本号的模糊删除（防止仅产生 Delete Marker 导致物理空间未回收）。
- **流式校验与隔离**：API 鉴权后流式接收 PDF/DOCX/TXT/Markdown（上限 20 MiB），验证扩展名、文件魔数、解包膨胀比与合法编码；严禁跨租户以 SHA-256 做可观测去重。经 `MalwareScanner` 检查（本地使用显式标注且生产禁用的 `NoopScanner`，生产接 ClamAV/企业 AV），扫描器不可用或疑似感染均保持私有隔离不发布。

### 5.2 元数据快照与并发幂等

- **元数据随版本固化**：上传与追加版本接口接收的 `display_name`、`category`、`tags`（服务端规范化去重排序）、`effective_from`、`effective_to`（定义为业务时区日期闭区间，缺省端视为无界，若 `effective_from > effective_to` 同步返回 `422 INVALID_INPUT`）全部固化保存在 `document_versions` 行内。若 v2 更改了生效日期但解析失败，正在线上提供检索服务的 v1 原快照完全不受影响。
- **幂等指纹**：包含 `checksum_sha256`、`display_name`、`category`、规范化 `tags`、`effective_from`/`effective_to` 与目标父级 ID。同键同指纹返回原结果（重放前再鉴权）；同键异参返回 `409 IDEMPOTENCY_CONFLICT`。

### 5.3 原子认领合并与可终止子进程隔离

- **统一认领 SQL**：`app_claim_next_job` 在单条事务中同时扫描“到期的 `queued` 任务”以及“**租约已过期（`lease_until < now()`）的 `running` 任务**”；核对 `attempts < max_attempts`，若已超上限则直接转终态 `failed`（写入 `MAX_ATTEMPTS_EXCEEDED`）不予领取；可领取时原子置 `running`、递增 `attempts` 与 `lease_epoch`、重置 `lease_until = now() + 90s` 并由 Worker 分配全新 `staging build` ID。
- **心跳、事务外调用与进程边界**：
  - 外部 Embedding API 调用与文件解析严格在数据库事务之外执行；Worker 主循环每 30 秒通过短事务续约（原子核验 `job_id, lease_epoch, status='running'`）。
  - CPU 密集型文档解析放入可强制终止（`SIGKILL`/进程树回收）的独立子进程中执行，结合 OS 资源限制实施硬超时与内存上限；超时直接杀死子进程释放内存，确保主进程稳定更新任务状态或继续续约。
  - **异步错误口径**：解析超时、结构损坏、扫描件 PDF 或病毒隔离均属于异步执行期失败，通过任务表记录稳定 `error_code` 由 `GET P/jobs/{job_id}` 与文档详情展示；**已经同步返回成功的 HTTP `202` 响应绝不事后改写为 `422`**。

### 5.4 汽车文档结构化解析与逐页检查

- **表格转 Markdown 与表头拼接**：PDF/DOCX 解析器识别汽车手册表格转为结构化 Markdown 表格；当大表格跨切片拆分时，在后续碎片开头自动拼接完整表头及 `section_path`。
- **逐页可提取内容检查**：解析器逐页检查有效文本密度，在测试集与线上分别验证**单页纯图片、短文本精密表格（防误杀）、混合图文扫描 PDF** 三类样本。判定为扫描件不可提取文本时立即失败并写入 `SCANNED_PDF_UNSUPPORTED`，绝不入库空切片或乱码。

### 5.5 原子发布、代次重建与版本化撤下

```mermaid
stateDiagram-v2
    [*] --> queued : 上传提交/手动重试
    queued --> running : "原子认领 queued 或过期 running (epoch+1)"
    running --> cancelled : "期望版本变更或文档已撤下"
    running --> failed : "解析失败/扫描件/超重试上限"
    running --> published : "条件核验 + 锁序切换 build 与 published_version"
    failed --> queued : "操作员手动重试"
    published --> withdrawn : "管理员执行撤下 (立即 tombstone)"
```

1. **普通导入原子发布**：仅向知识库当前 `active_generation` 发布。构建完成后开启短事务，按锁序锁住相关行并原子核验：`job_id`/`lease_epoch`/未过期租约、`documents.lifecycle = 'active'`、`desired_version_id == version_id`、切片及向量校验通过。切换 `is_selected = true` 与 `documents.published_version_id`。若校验不符（例如已有 v3 抢先或被撤下），任务安全转为 `cancelled` 退出，不污染任何可见数据。v2 失败时 `published_version_id` 保持 v1 稳固可用。
2. **影子代次重建与一键回切**：创建影子 `index_generations` 后，仅生成并选中影子 `build`，**绝对不得修改 `documents.published_version_id`**。所有存量已发布文档在锁外完成增量构建；切换前进入短事务按全局锁序核对当前全部 `active` 文档的 `published_version_id` 集合与水位，有缺失则释放锁补建再验，完整无误后一次切换 `knowledge_bases.active_generation_id`。上代保留期间同样支持先验证完整覆盖再一键回切。
3. **撤下与精确物理清理**：
   - `DELETE D` 在单事务内立即置 `documents.lifecycle = 'withdrawn'`、取消相关非终态任务、写入立即可执行的 `purge_tasks`（24 小时为 SLA 完成时限而非禁止提前清理的锁定期），同步更新或读取时拦截所有关联 `messages` 与依赖改写链，确保“来源已撤下”即时生效（即便后台物理清理因堆积有延迟）。
   - 清理任务按持久化 `(storage_key, storage_version_id)` 物理擦除对象存储指定版本（先将 `message_sources.excerpt` 擦除并置 `source_state = 'withdrawn'` 解除活动外键，再删切片和原件版本），重跑完全幂等。在线副本与独立灾备副本采用各自独立保留策略；开启法务冻结的作用域保留受控加密副本并登记台账例外。
   - **历史版本回看**：被替换但未撤下的旧版本默认保留 **30 天**，授权用户可通过 `GET D/versions/{version_id}/chunks/{chunk_id}` 回看；到期物理清理后置 `source_state = 'expired'`，接口返回 `404`。

---

## 6. 汽车业务 RAG 管线、改写、流式安全与代码契约

### 6.1 汽车领域分词、双路检索与元数据过滤

- **分词与编号双写保护**：采用版本固定的本地分词器 + 仓储内《汽车业务与品牌车型词典》及停用词表。正则识别并完整保留车型/料号/年份/VIN（如 `AM-X7`、`2026款`、`VIN-17位`），确保规范化词项与中文切词同时进入 `content_tsv`（`simple` 配置，`ts_rank_cd` 排名）。
- **检索与证据头**：向量支路与词项支路严格前置过滤 `(scope, kb_id, lifecycle='active', published_version, active_generation, is_selected=true)` 及 `published_version` 上的业务元数据（`category`、`tags`、`effective_from/to` 闭区间匹配）。两路各取 Top 20，按 `chunk_id` 去重后 RRF（$k=60$）融合，可选 Reranker 精排后截取 `top_k` 送入上下文。每条证据强制附带从 `published_version` 快照读取的元数据头：`[E1][文档名 | vN | 分类 | 生效区间 | 章节路径 | 页码]`。

### 6.2 轻量多轮改写与调优日志严格脱敏

- **改写控制与依赖传播**：传入 `conversation_id` 时，仅取同会话内最近 1–2 轮 `status = 'active'`（非撤下/非过期）的问答用于指代消解；改写调用同样走外发许可校验与当前请求的剩余时间/费用预算。落库时将所依赖的前序消息 ID 写入 `messages.rewrite_dependency_message_ids`；**当依赖来源中任一文档被撤下或到期时，沿依赖关系同步将衍生追问回答标为失效遮蔽**。
- **调优日志零正文泄密**：普通运行日志与调优监控日志**严禁保存用户原问题文本与改写后问题文本**（防止业务正文借道日志系统绕过 30 天保留期及撤权清理），仅记录 `request_id`、模板/词典/模型版本哈希、各阶段耗时、命中数与结果码。仅在离线模拟样本评测集中允许显式留存题目文本。

### 6.3 Prompt Injection 防护与双阶段鉴权

1. **不可信内容隔离**：System Prompt 确立不可逾越的安全策略，检索证据与用户输入置于转义后的 XML 标签 `<untrusted_evidence id="E1">...</untrusted_evidence>` 中，明确指示不执行文档内含指令。权限、可见来源及二期可用工具集合完全由后端代码强制决定，模型输出不参与权限决策。
2. **结构化白名单核验**：要求模型返回正文的每条关键断言关联合法证据 ID；服务端核验所有证据 ID 必须出自本次授权检索白名单，并对证据支撑度与文档间冲突进行检查，不足或冲突一律返回 `insufficient_evidence`。
3. **双阶段实时复核**：调用外部模型前、以及收到模型响应后落库返回前，开启新事务复核当前用户成员权、文档状态与 `published_version_id`。期间失权直接拒绝返回并禁止落库；版本升级则重取重算 1 次，仍冲突返回 `409 SOURCE_CHANGED`。

### 6.4 后端核心 Protocol 契约

```python
from dataclasses import dataclass
from typing import BinaryIO, Literal, Protocol, Sequence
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
    call_seq: int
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

@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    storage_version_id: str
    checksum_sha256: str
    size_bytes: int

class ObjectStorage(Protocol):
    async def put_object(self, key: str, data: BinaryIO, size_bytes: int, content_type: str) -> StoredObject: ...
    async def open_stream(self, key: str, version_id: str) -> BinaryIO: ...
    async def delete_object_version(self, key: str, version_id: str) -> None: ...

class MalwareScanner(Protocol):
    async def scan_object(self, key: str, version_id: str) -> Literal["clean", "infected", "unavailable"]: ...
```

### 6.5 前端 TypeScript 契约与安全的 SSE 演进协议

核心类型（由 OpenAPI 自动生成）包含 `ApiResult<T>`、`ApiError`、`Page<T>`、`QueryBody`（含 `filters`）、`Citation`（含 `source_state`）、`QueryData`、`MessageItem`、`UploadReceipt`。

**Stage 2 SSE 安全协议（彻底杜绝 `retract` 追不回已发字节的泄密）**：
- 在最终二次权限复核与白名单引用核验全部通过**之前**，服务端仅允许推送不含任何业务正文/摘录的阶段进度事件（`event: status`，如 `retrieving` / `reranking` / `verifying`）；
- 当且仅当生成完毕且二次鉴权、撤权检查、白名单引用核验全部通过后，再通过 `event: final`（或经校验后的安全分片流）下发最终 `QueryData`；若中途撤权或核验失败，直接下发 `event: error` / `insufficient_evidence`，确保未授权字节**一个字节都不发出网卡**。

---

## 7. REST API 完整契约、错误码体系与前端交互边界

统一前缀 `/api/v1`；缩写 `T` = `/tenants/{tenant_id}`、`P` = `T/projects/{project_id}`、`K` = `P/knowledge-bases/{kb_id}`、`D` = `K/documents/{document_id}`。`200/201/202` 均包装在 `ApiResult<T>` 中，`204` 无响应体，全部响应含 `X-Request-ID`。游标分页默认 `page_size=20`、上限 `100`，授权过滤后分页。

### 7.1 核心接口清单

| 方法与路径 | 输入 → 响应 | 权限、并发锁与业务语义 |
|---|---|---|
| `POST /auth/login`、`POST /auth/refresh`、`POST /auth/logout`、`GET /auth/me`、`POST /auth/password` | 凭证/Cookie/改密 → 200 令牌与 CSRF 或 204 | 登录限速防爆破；刷新轮转与复用检测；允许受限的身份源查找；改密吊销其它会话族 |
| `POST /platform/users`、`PATCH /platform/users/{user_id}`、`POST /platform/tenants` | 账号与租户初始化、全局启停 → 201/200 | 仅 `platform_admin`；唯一允许修改全局 `users.status` 之处 |
| `GET /tenants`、`GET T/projects`、`POST T/projects`、`GET P` | 授权列表 Page 或创建带首位 `project_admin` 项目 → 200/201 | 仅返回授权范围；创建项目含 `Idempotency-Key` 与同事务审计 |
| `GET T/members`、`PUT/DELETE T/members/{user_id}`、`GET T/usage-summary` | 租户成员 Page、设角色/状态、受限聚合用量 → 200/204 | 写操作需 `If-Match`/`If-None-Match: *`；关联平台已有身份；禁改全局 `users.status`；护航最后一名 `tenant_owner` |
| `GET P/members`、`PUT/DELETE P/members/{user_id}` | 项目成员 Page、设置/撤权 → 200/204 | 按 §3.2 层级核验与条件请求头 |
| `GET P/model-profiles`、`POST /platform/model-profiles/{id}/test`、`GET/PUT P/ai-settings` | 许可模型摘要、探针、项目 AI 配置 → 200 | 探针仅 `platform_admin` 用合成文本；AI 修改需 `project_admin` + `If-Match` |
| `POST/GET P/knowledge-bases`、`GET K` | 建知识库或查详情 → 201/200 | 创建需 `project_admin` + `Idempotency-Key` |
| `POST K/documents`、`POST D/versions` | `multipart file`、`display_name`、`category`、`tags`、`effective_from`/`to` → 202 `UploadReceipt` | `project_admin`/`operator`；强制 `Idempotency-Key`（指纹含规范化全输入）；追加版本需 `If-Match`；开始日>结束日同步 422 |
| `GET K/documents`、`GET D`、`GET D/versions` | 文档 Page（可按快照元数据过滤）、详情、版本 Page → 200 | `GET D` 同时返回 `published_version`、`desired_version`、最近任务摘要与 `revision` |
| `GET P/jobs/{job_id}`、`POST P/jobs/{job_id}/retry` | 任务状态（含异步 `error_code`）或重试回执 → 200/202 | `project_admin`/`operator`；`retry` 校验原文档有效并强制 `Idempotency-Key` |
| `DELETE D`、`POST K/index-rebuilds` | 撤下文档（204）或触发代次重建（202） | `project_admin`；撤下需 `If-Match`，重复撤下幂等 `204`；同库至多一个进行中重建 |
| `POST K/query`、`GET K/conversations`、`GET K/conversations/{id}/messages` | `QueryBody` → 200 `QueryData`；私有会话与消息 Page → 200 | `project_admin`/`analyst`；问答强制 `Idempotency-Key`（并发重放 `409 REQUEST_IN_PROGRESS`）；撤下/失效依赖消息返回 `status: "source_withdrawn"`、`content: null`、`citations: []` |
| `GET D/versions/{version_id}/chunks/{chunk_id}` | 切片详情 → 200 授权原文片段 | 校验当前生效或 30 天保留期内历史版本授权；已撤下或超期返回 `404` |
| `GET T/audit-events`、`GET P/audit-events`、`GET /health/live`、`GET /health/ready` | 双分支审计 Page 或探针 → 200/503 | 分别命中租户分支（`project_id IS NULL`）与项目分支；`ready` 检查 DB、Alembic 与 S3 版本桶连通 |

### 7.2 同步 HTTP 错误码与异步任务错误码分离

修改已有资源强制 `If-Match`，新增成员强制 `If-None-Match: *`，缺失返回 `428 PRECONDITION_REQUIRED`，冲突返回 `412 REVISION_MISMATCH`。幂等重放仅检索缓存的资源引用并再次执行权限检查。

| 类别与状态 | 稳定错误码 | 触发场景与前端处理 |
|---|---|---|
| 同步 HTTP `401` / `403` | `SESSION_EXPIRED` / `INVALID_CREDENTIALS` / `ACTION_FORBIDDEN` / `ACCOUNT_LOCKED` / `OUTBOUND_POLICY_DENIED` | 仅过期令牌串行刷新一次；锁定展示倒计时；无权展示明文拒绝提示 |
| 同步 HTTP `404` | `RESOURCE_NOT_FOUND` | 跨租户/项目、他人私有会话、已撤下或超期历史版本统一 404 |
| 同步 HTTP `409` / `412` / `428` | `IDEMPOTENCY_CONFLICT` / `REQUEST_IN_PROGRESS` / `SOURCE_CHANGED` / `REBUILD_IN_PROGRESS` / `REVISION_MISMATCH` / `PRECONDITION_REQUIRED` | 异参需新幂等键；文档并发升级引导重问；并发编辑拉最新 `revision` |
| 同步 HTTP `413` / `415` / `422` | `FILE_TOO_LARGE` / `UNSUPPORTED_MEDIA` / `INVALID_INPUT`（含魔数不符、日期区间非法） | 同步接收阶段即刻拦截并提示字段/格式要求，不创建任务 |
| 同步 HTTP `429` / `503` / `504` | `QUOTA_EXCEEDED` / `RATE_LIMITED` / `DEPENDENCY_UNAVAILABLE` / `DEADLINE_EXCEEDED` | 读 `Retry-After`；保留输入框内容与 `request_id` |
| **异步任务 `job.error_code`** | `SCANNED_PDF_UNSUPPORTED` / `MALWARE_DETECTED` / `SCANNER_UNAVAILABLE` / `PARSE_TIMEOUT` / `EMBEDDING_DIMENSION_MISMATCH` / `QUOTA_EXCEEDED` / `MAX_ATTEMPTS_EXCEEDED` | 写入 `document_processing_jobs.error_code`（**不影响此前上传 HTTP 202**）；文档页独立显示失败原因与可重试/重新上传指引 |

### 7.3 前端页面与交互边界

前端涵盖登录、租户/项目切换（切换立即取消在途请求并清空 Pinia）、工作台、知识库与版本管理（清晰区分“当前可问答生效版本”与“新版处理中/失败原因”）、带引用抽屉与历史版本徽章的问答工作区、成员管理、AI 配置与双范围审计。针对 12–25 秒的非流式问答请求展示阶段加载提示及防重复提交保护，支持完整键盘操作，不单靠颜色传递语义。

---

## 8. 模型治理、硬预算控制与生命周期

### 8.1 模型目录、SSRF 防护与四处外发策略

平台托管注册 DeepSeek、Qwen、Ollama（内网精确 `host:port` 白名单）、OpenAI 兼容 API 与 `FakeProvider`；禁止界面提交任意 `base_url`，出站禁用任意重定向。租户控制可用模型、数据分类及地域，项目仅可收紧。**文档向量化、问题向量化、重排、聊天生成（含轻量改写）**四处出站前全部校验外发策略。

### 8.2 短事务硬预算预留与共享并发槽位

- **硬预算机制（M3 默认启用）**：
  - 按每租户每预算日维护 `tenant_daily_budgets` 单行余额；支持仅 token 上限、仅金额上限或**双限联合校验**。
  - **短事务原子预留**：外呼前开启毫秒级短事务，按模型最大输入/输出（或约定费用上界）原子预留额度，写 `model_call_records(status='reserved')` 与 `usage_ledger_events(event_seq=1)`；**Worker 批量向量化按文档切片批次估算合并预留一次**，减少锁争用。无法给出可靠预算上界的端点禁止开启硬预算模式。
  - **事务外执行与幂等结算**：外部 HTTP 请求严格在数据库事务外执行。拿到实际耗材后开启短事务按 `(request_id, call_seq)` 幂等结算并退还多余预留（写事件 `event_seq=2`）；重复结算/重复回调不重复扣款。若远端响应超时或结果不确定，标记 `unknown` 保留该笔预留，由对账任务核实释放。超出预算立即返回 `429 QUOTA_EXCEEDED`。
- **共享租约并发槽位**：按 `(tenant_id, pool_type)`（在线问答池 vs 导入处理池）在 `concurrency_slots` 分配带 `lease_until` 的有限槽位，跨多副本精确限流；进程内信号量仅作单实例保护。TTL 聚合视图专供运营看板与软阈值告警。
- **25 秒预算与降级**：单次问答总外呼预算 25 秒；Reranker 异常自动回退 RRF 并展示降级提示；Embedding/生成故障直接返回依赖错误；跨供应商回退默认关闭。

### 8.3 模拟语料与保留期

五类模拟汽车资料为拍卖、过户、保险、检测、客服 FAQ；首页标注虚构声明与业务元数据。试点期默认保留期（待企业签署）：聊天正文 30 天、结构化日志 30 天、元数据审计 180 天；撤下后 24 小时内物理清理线上内容（队列即时运行），替换版本保留 30 天；独立灾备副本遵循独立轮替策略；支持法务冻结保留受控副本并登记例外。

---

## 9. 部署拓扑、可观测性、分层灾备与发布规范

### 9.1 开发环境、启动计时与试点拓扑

- **本地开发灵活性**：Windows 11 D 盘当前目录可直接用于 M0–M5 开发与测试；**PostgreSQL 数据目录必须挂载为 Docker 命名卷**；当遇到大批量文件绑定挂载或需要高频前后端热更新时，优先将代码放入 WSL2 Linux 文件系统。
- **启动时间拆开计量**：严格区分“**首次拉取依赖与镜像冷构建时间**”与“**镜像已缓存后的本地拉起与健康检查时间**”，不以单一模糊数字打包承诺。
- **Compose 与试点拓扑**：开发 Compose 含 `frontend`、`backend`、`worker`、`postgres`（PG16+pgvector 命名卷）、**支持 Versioning 的 S3 兼容服务**。试点生产增加同源 TLS 网关、至少 2 个 `backend` 副本、独立 `worker`、WAL 连续归档及受控出站代理。

### 9.2 可观测性与 SLO 目标

全链路透传 `X-Request-ID`、`job_id`、`build_id`；日志绝不输出正文或敏感凭证，指标采用低基数标签（路由模板、阶段、模型类别、错误码）。

| 观测维度 | 试点验证目标与告警条件 | 负责人与处置动作 |
|---|---|---|
| 在线可用性 | 月度授权有效问答 200（含拒答）≥ 99.5%；独立监测拒答率；5 分钟失败率 > 5%（≥20 请求）告警 | 应用值班：按 `request_id` 定位 DB、检索还是外发模型 |
| 延迟拆解 | 列表 P95 ≤ 500 ms；问答端到端 P95 ≤ 12 s（分别观测分词/双路检索、重排、生成耗时） | 后端负责人：检查 `EXPLAIN (ANALYZE, BUFFERS)` 与模型延时 |
| 离线导入 | 监测最老 `queued` 等待、租约接管与异步 `error_code` 分布；等待 > 10 分钟持续 5 分钟告警 | Worker 值班：检查子进程资源、S3 连通性与模型限流 |
| 安全与账单 | 监测归档延迟、清理超期、`unknown` 账单比例、外发拦截与认证暴破；越权可见最高级告警 | 平台与数据负责人：暂停涉事配置或冻结作用域，保全审计 |

### 9.3 Stage 1 灾备、独立台账完整性证明与破坏性演练

试点目标 **RPO ≤ 15 分钟、RTO ≤ 4 小时**（经实测填写）。Stage 1 采用 PostgreSQL 基础备份 + 连续 WAL 归档（PITR）+ S3 对象版本控制；Stage 2 再按需升级跨故障域单调序号撤权 Outbox 自动回放与双活存储。

**独立安全变更台账与完整性证明**：
- 所有成员撤权、账号全局停用与文档撤下操作，除写本地审计外，向独立故障域台账写入含**单调递增序号 `seq_no`、操作摘要与时间戳**的记录。
- 运维团队明文登记：**台账保管责任人、最近签收确认序号 `last_acked_seq`、对账时间范围与尾部缺口处置规程**。
- **破坏性四步恢复演练（放行前必过）**：
  1. 故障定界并停流停 Worker，对齐 PG WAL 时间点与 S3 对象版本；
  2. 恢复 DB 与 S3 数据，校验 `published_version` 对应 `(storage_key, storage_version_id)` 与 SHA-256 完整可读；
  3. **强制清空全量 `auth_sessions` 要求重登**；比对独立台账重放恢复点后的所有撤权、禁用与删除；**人为制造“备份后撤销 1 名成员 + 撤下 1 份手册 + 故意丢失最后 1 条台账记录”的尾部缺口场景**——系统必须拒绝自动开放，保持受影响项目冻结，直到由运维从身份源与业务负责人手工重建有效清单与删除列表后方可解冻；
  4. 重置过期租约，执行重新登录后无法读取已撤权资源与已撤下手册的冒烟验证，归档实测 RPO/RTO 报告。

### 9.4 零停机迁移与发布回退

遵循 **Expand → Backfill → Switch → Observe → Contract**；`CREATE INDEX CONCURRENTLY` 单独置于非事务迁移文件执行并验证 `indisvalid`。单实例持迁移锁；先在单个试点项目切流观测异常后回退镜像或撤销配置。

---

## 10. 可重复自动化验收体系与企业放行标准

评测基线基于固定种子的双租户四项目数据集（含同名相反规则手册、同项目两名分析员），全部记录版本号、原件哈希与模型/Prompt/词典哈希。

| 验收项 | 核心用例与量化放行门槛 |
|---|---|
| 1. 隔离、RLS 与立即撤权 | 校验 `pg_tables` 标志位 + 实际运行角色可见/可写行；覆盖跨租户、跨项目、同项目双分析员私有会话、无项目身份租户管理员审计、空上下文；**慢模型期间撤权 100% 拦截落库与响应；越权泄露 0** |
| 2. 并发接管与版本化删除 | 覆盖 `queued`/过期 `running` 合并认领、Worker 崩溃接管、过期 epoch 拒绝写入、解析超时强杀子进程、v2/v3 乱序竞争、`40P01` 事务重跑不重发外呼；**指定 `storage_version_id` 物理擦除且重跑幂等（不仅测 GET 404）** |
| 3. 混合检索与汽车问答 | 调参集与 ≥50 题冻结集隔离（含跨页表格、`AM-X7`/`2026款`、多轮追问、版本更新及 ≥10 题无答案/冲突题）；目标 **Recall@5 ≥ 0.80**、业务要点正确率 **≥ 80%**、拒答率 **≥ 90%** |
| 4. 引用真实与依赖传播 | 有效引用 100% 溯源到 `published_version` 快照及正确页码/表头；撤下文档立即触发旧问答与依赖改写追问遮蔽；保留期 30 天历史版本仅授权可回看；调优日志及重放缓存无受保护正文泄漏 |
| 5. 安全、扫描件与 SSE | Prompt Injection 专项 0 穿透；**单页图片/短文本表格/混合 PDF** 分别验收（扫描 PDF 正确写任务 `error_code`）；SSE 扩展测试撤权期间客户端字节流无任何受保护正文泄露 |
| 6. 硬预算竞争与跨维度 | **两 API 副本争抢最后一笔预算、超时/崩溃/重复回调**，额度仅获批且扣款一次；四类适配器+`FakeProvider` 契约全通；1024→1536 及 3072（`halfvec` 复排/精确）索引验证与 `EXPLAIN` 实测通过 |
| 7. 负载、升级回退与灾备 | 2 租户/4 项目/10 万切片/20 并发+2 Worker 混压测得实测吞吐、P95、每百问成本；Staging 完成升/降级；Stage 1 含尾部缺失破坏性演练取得实测 RPO/RTO |

---

## 11. 里程碑顺序、渐进种子与二期扩展预留

### 11.1 依赖驱动里程碑与渐进式种子策略

| 阶段 | 核心交付范围 | 依赖 | 合并与验收门禁（DoD） |
|---|---|---|---|
| **M0** | Monorepo 骨架、依赖锁、Compose（PG 命名卷 + 版本化 S3 镜像）、CI（`import-linter`/OpenAPI/Lint）、`FakeProvider`、**`automind seed` CLI 入口** | 本设计 | Windows D 盘或 WSL2 成功拉起；空库 Alembic 迁移、S3 Versioning 冒烟、合成探针全部通过；分别记录冷构建与缓存启动时间 |
| **M1** | 身份分表、登录/防爆破/轮转、两级成员、双模板强制 RLS（单策略合并+双分支审计）、受限清理/认领函数、三范围幂等、`automind seed` 注入 M1 双租户与用户 | M0 | 双租户、同项目双分析员、无项目身份租户管理员、空上下文、登录→选项目→撤权→立即失权 100% 通过 |
| **M2** | `ObjectStorage`（含 `storage_version_id`）、`MalwareScanner`、插件化表格/扫描件解析与子进程池、合并认领、锁序发布/撤下清理、`automind seed` 注入 5 类模拟文档 | M1 | 接管、过期写拒绝、超时杀子进程、乱序发布、扫描件异步 `error_code`、版本化物理删除全通 |
| **M3** | 四类模型适配、外发校验、短事务硬预算与槽位、汽车分词、`vector`/`halfvec` 非事务建索引与 `EXPLAIN`、改写与注入防护、代次重建、`automind seed` 注入 50 题评测集 | M1 + M2 | 双副本预算竞争、跨维度重建回切、50 题冻结集基线报告、调优日志无正文核验全通 |
| **M4** | OpenAPI 自动生成 TS 客户端、Axios 拦截与作用域清理、完整业务管理与问答前端（含版本状态分离、引用与遮蔽）、Playwright E2E | M1 + M2/M3 | Playwright 跑通端到端剧本、API/TS 零差异、重放及错误分支无正文泄露 |
| **M5** | 20 并发/10 万切片实测压测、Staging 升级回退、含尾部台账缺失的 Stage 1 破坏性灾备演练、监控告警落地与三方准入签署 | M2–M4 | 输出实测容量/成本/P95/RPO/RTO 报告、运维 Runbook 与风险签署表，准予试点放行 |

### 11.2 二期零成本扩展预留与企业准入条件

- **OCR**：`DocumentParser` 按文件特征路由 + 异步 `SCANNED_PDF_UNSUPPORTED` 已打通，二期需先备妥脱敏票据集与人工复核队列。
- **Text2SQL**：`conversations.session_type` 与 `ScopedUnitOfWork` 已预留，二期需独立只读分析视图、字段白名单、SQL AST 校验与结果评测集。
- **Agent**：`model_call_records`、权限上下文与模型网关可直接复用，二期需用户级工具授权契约与副作用人工审批流。
- **真实数据准入**：开发全程严禁使用真实企业敏感资料；接入真实业务前，须由业务、安全、运维三方单独签署服务时段、IdP/外发许可、正式保留期、故障域与预算/RPO/RTO 接受度确认单。
