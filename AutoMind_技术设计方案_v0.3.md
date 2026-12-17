# AutoMind 企业级汽车业务智能助手 · 技术设计 v0.3

**修订日期** 2026-12-06　｜　**基线状态** 待工程实施与试点验证　｜　**前版** v0.2

首期交付给汽车业务团队的是一个按项目隔离的知识库。以拍卖运营为例，项目操作员发布新版交割手册后，分析员应能查到当前流程、看到引用来自哪一版；新版处理失败时仍能查到上一版。业务管理员能撤下错误制度，值班人员能查清哪次导入或模型配置变更引发了问题。

开发和验收沿用完全模拟的汽车业务资料、Windows 11 + Docker Desktop、Vue 3 + TypeScript + Element Plus、FastAPI、PostgreSQL + pgvector。支持 DeepSeek、Qwen、Ollama 和 OpenAI 兼容 API。首期覆盖上传、检索、带证据问答、成员和模型管理、审计与恢复。OCR、Text2SQL、Agent 各自另行立项。本文给出开发基线；性能、质量及恢复数字均为待验证的目标。

## 1. 原方案审查与修订索引

| 优先级 | v0.2 位置和不足 | 对企业使用的影响 | 本版修订与验收入口 |
|---|---|---|---|
| 阻断开发 | §3.6 的 messages 缺租户和项目列，§3.7 又要求所有业务表均有；会话缺少私有读取规则 | 同项目成员也可能看见他人问答，后台任务可能读到错误项目 | §3–4 复合外键、事务上下文、会话所有者检查；用两个租户和同项目两名用户验证 |
| 阻断开发 | §3.3 有成员管理权限，§6 没有成员变更接口；模型测试所需平台角色也无来源 | 运维只能手工改库，离职撤权与审计难以验证 | §3、§7 明确授权主体、最后一名所有者保护及变更接口 |
| 阻断开发 | §3.5 把文件路径放在文档上，§3.6 任务只指向文档；§7.2 直接写切片后设置 indexed | 旧任务可能覆盖新版，替换失败会使原制度不可查 | §4–5 不可变版本、构建批次、租约、条件发布和重建切换 |
| 阻断开发 | §5 的问答请求重复携带知识库；§5.1 成功信封与 §6 示例不一致；引用缺版本 | 前后端生成不同契约，旧引用会指向新制度 | §6–7 单一路径范围、统一信封、版本引用及生成客户端 |
| 试点前 | §7 将 PostgreSQL 词项召回写成 BM25，未定义中文词项、元数据或严格过滤下的评估 | “二手车过户”和业务编号可能漏召回，离线成绩难复现 | §6 固定分词和排名函数，按项目及车型编号做对照评估 |
| 试点前 | §3.4、§10 定义了模型配置与密钥，但未说明哪些项目可向哪些端点发送片段 | 切换聊天模型或重排模型可能突破企业的获批的数据处理范围 | §3、§8 对每类调用校验租户策略，明确费用、超时与降级 |
| 试点前 | §11 的部署目标是本地演示；§13 缺负载口径、恢复演练、告警责任 | 演示成功后仍无法估计容量、停机影响和恢复时间 | §9–10 给出试点拓扑、观测口径、数据库与原件联合恢复和放行记录 |
| 排期前 | §14 将 OCR、Text2SQL、Agent 排入第 5–7 周，§17 首期只验收 RAG | 试点可靠性工作与新功能争用同一交付窗口 | §11 按依赖交付；扩展模块在首期验收后独立评审 |

## 2. 架构与维护边界

采用模块化单体，API 和 Worker 共用一个版本化后端镜像，以两个进程部署和扩缩容。首期任务状态由 PostgreSQL 持久化。一个请求内可用同一个 Unit of Work 提交跨模块业务事务；跨对象存储、模型和数据库的步骤使用持久状态、幂等和对账恢复。

| 模块与建议目录 | 拥有的数据或契约 | 允许的依赖 |
|---|---|---|
| backend/app/identity、access | 账户、会话、平台身份、租户/项目成员和动作判定 | 存储库、时间和密钥接口 |
| knowledge、ingestion | 知识库、文档版本、文件、构建、任务；对外提供有效来源读取 | access、文件存储、模型网关 |
| retrieval、qa | 检索计划、引用、会话、消息、评测；只接收授权范围 | knowledge 的只读接口、access、模型网关 |
| model_gateway | 供应商适配器、能力、外发策略、配额和调用记账 | 凭证解析器、HTTP 客户端 |
| audit、ops | 审计追加、清理对账、指标和故障手册 | 由应用服务发出脱敏事件 |
| api/v1、worker | 解析请求或领取任务、开启事务、调用用例、翻译错误 | 不直接拼查询或调用供应商 |
| frontend/src/features、api/generated | 页面、表单和状态；由 OpenAPI 生成类型 | 仅经统一 API 客户端访问服务 |

每个业务模块内组织 schemas、service、repository；数据库迁移统一在 backend/migrations。依赖锁文件、部署清单、模型/提示词/分词配置和评测集均版本化。docs/adr 记录影响权限、可见性、数据迁移或供应商的决策、备选项和回退条件。OpenAPI 由 FastAPI/Pydantic 导出，CI 重建 TypeScript 客户端并检测差异。表结构以 Alembic 迁移为准，关键行为以集成测试为准。修改一种契约时由模块负责人同批更新调用方、测试和变更说明。

## 3. 身份、权限与信任边界

用户先登录，再选择租户和项目。租户所有者/管理员管理成员和项目元数据；项目正文、检索和会话需要有效项目身份。权限按动作计算，平台运维身份只管理部署级模型目录和健康探测。用例先验证用户、租户、项目均启用，再查两级有效成员关系、资源归属及动作。任何来自路径的 UUID 都只是待验证的选择。

| 动作 | 允许主体 | 附加条件 |
|---|---|---|
| 创建项目、管理租户成员 | tenant_owner、tenant_admin | 仅 owner 能任免 owner/admin；禁止删除、冻结或降级最后一名有效 owner；锁租户行串行修改 |
| 管理项目成员 | 租户 owner/admin 或 project_admin | 目标必须是本租户有效成员；项目管理员任免由租户 owner/admin 负责；创建项目时指定首位管理员 |
| 列项目元数据 | 租户 owner/admin 或该项目有效成员 | 租户管理视图只含管理字段；正文另行鉴权 |
| 查知识库、文档及可用来源 | project_admin、analyst、operator、auditor | 仅本项目；正文同时校验文档状态 |
| 建知识库、删除文档、切换项目模型、重建索引 | project_admin | 模型、空间须在租户许可清单内 |
| 上传、上传新版、失败重试、查看任务 | project_admin、operator | 每次核验资源父子关系 |
| 问答、读取自己的会话 | project_admin、analyst | 会话绑定 user、项目和知识库；不得代读其他人的会话 |
| 看审计 | 租户 owner/admin 查看租户管理事件；project_admin、auditor 查看本项目事件 | 审计默认只含元数据；读取审计自身留痕 |
| 测试平台模型、维护端点 | 受控赋予的 platform_admin | 仅用固定合成探测文本；平台运维无隐式业务数据权限 |

**认证与撤权。** 本地账号用于模拟试点，密码使用 Argon2id，访问令牌 15 分钟，前端内存保存。刷新令牌为随机不透明值，数据库只存哈希、族 ID、到期与撤销时间，初始最长 7 天；同源 Secure、HttpOnly、SameSite Cookie，刷新与退出校验 Origin 和 CSRF token。刷新轮转并检测复用，前端同一会话串行刷新。访问令牌验证签名、issuer、audience、exp 和 sid；每次访问检查服务端会话与实时成员状态。退出、禁用用户或撤权后下一请求立即失去对应权限。预置平台管理员通过受审计的部署引导建立，普通 API 不授予平台身份。企业试点接入现有 IdP 时使用 OIDC，按 issuer+subject 绑定账户，管理员执行 MFA；由企业确认 IdP、离职同步和应急管理员责任人。

**数据库边界。** 全部项目业务表启用并强制 RLS。迁移账户、API 账户、Worker 账户分离，运行账户非表所有者、无 BYPASSRLS。每个短事务在校验后用事务级 set_config 设置 user/tenant/project；USING 与 WITH CHECK 同时约束读写和作用域，缺失上下文即拒绝。私有会话和消息检查 owner。登录、列租户、列授权项目走只返回自身成员或授权元数据的窄接口，不能靠先选项目才能发现项目。Worker 使用只可认领队列元数据的数据库函数，其执行权限仅授予 worker；固定 search_path、限定对象名，由受限角色拥有，返回 job、scope 和租约。后续事务绑定该任务、作用域及有效租约，限定输入版本，禁止通用全库业务读取。测试覆盖实际运行角色、空上下文、事务回滚、池连接复用、同项目不同会话所有者和工作进程接管。参考 [PostgreSQL 行安全策略](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)。

**前端边界。** 切换项目或登出时取消请求，清除 Pinia 中的会话、列表、引用和上传状态。响应按请求发起时的 scope 验证，丢弃晚到响应。受保护内容使用 Cache-Control: no-store。按钮按权限显示；直接请求相同资源时服务端执行同一判定。

## 4. 数据模型与不变量

UUID 作主键；业务时间使用 timestamptz，API 输出 UTC ISO 8601。下文 scope 表示实际两列 (tenant_id, project_id)。项目父表声明 UNIQUE(tenant_id,id)，项目业务父表声明 UNIQUE(scope,id)，子表使用含完整 scope 的外键。引用同一文档、知识库或版本的多条边另设复合候选键约束共同父级。角色、状态、计数和版本号用 CHECK/唯一约束验证。

| 表 | 核心字段和关系 |
|---|---|
| users、auth_sessions、platform_roles | users(id,email_norm UNIQUE,username,password_hash,status)；sessions(user_id,family_id,token_hash UNIQUE,expires_at,revoked_at)；平台角色独立授予并审计 |
| tenants、tenant_memberships | tenants(id,slug UNIQUE,name,status)；成员 UNIQUE(tenant_id,user_id)，记录 role、status、revision |
| projects、project_memberships | projects(id,tenant_id,name,status,revision)；成员 UNIQUE(scope,user_id)，外键连项目及 (tenant_id,user_id) 租户成员 |
| model_profiles、tenant_model_grants、project_ai_settings | profile 含供应商、不可变模型修订、能力、端点分类、credential_ref、维度与启用状态；租户授权主键 (tenant_id,profile_id)；项目设置每项目一行，记录 chat、可空 reranker 与 revision |
| embedding_spaces、knowledge_bases、index_generations | space 固定模型修订、维度、距离度量与预处理签名；知识库含 scope、active_generation_id；generation 属于唯一知识库和空间，含分词/切片版本、状态及构建水位 |
| documents | scope、kb_id、display_name、lifecycle、desired_version_id、published_version_id、revision；两指针均只能指回本文件版本；新建时已发布指针可空 |
| document_versions | scope、document_id、version_no、storage_key UNIQUE、checksum、size_bytes、MIME、uploader_id、created_at；UNIQUE(scope,document_id,version_no)；原件及编号不可变 |
| document_builds、document_chunks | build 关联同库的 version、generation 和一轮构建，状态 building/ready/failed；每个 (version,generation) 至多一个已选可见 build；chunk 属于唯一 build，UNIQUE(build_id,chunk_index)，含 content、tsvector、vector(D)、页码或章节/段落定位 |
| document_processing_jobs | scope、kb_id、version_id、generation_id、build_id、task_type、status、attempts、next_run_at、lease_until、lease_epoch、error_code；同一版本/代次/任务类型至多一条非终态任务。知识库级 rebuild 父任务只绑定 kb 和 generation，version/build 为空；文档子任务经 parent_job_id 归集，数据库按 task_type 检查必填列。每库同时至多一个活动重建 |
| conversations、messages、message_sources | 会话绑定 scope、kb_id、owner_user_id；消息含 scope、conversation_id、role、正文、model_revision、prompt_version；来源关联消息与同知识库 version、chunk 和位置，删除后保留已撤下标记 |
| idempotency_records、usage_ledger | 幂等唯一键 (scope,actor_id,operation,resource_key,key)，含 request_hash、状态、结果引用、过期时间；用量按租户/项目/请求/调用序号唯一，记录预留、实际或未知用量 |
| audit_events、purge_tasks | 追加式审计含 tenant、可空 project、操作者、动作、资源、结果、request_id、时间；清理任务记录目标、截止时间、状态和尝试次数。平台事件使用独立权限域 |

**发布与引用关系**

```mermaid
erDiagram
    KNOWLEDGE_BASES ||--o{ DOCUMENTS : contains
    KNOWLEDGE_BASES ||--o{ INDEX_GENERATIONS : owns
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : versions
    DOCUMENT_VERSIONS ||--o{ DOCUMENT_BUILDS : supplies
    INDEX_GENERATIONS ||--o{ DOCUMENT_BUILDS : indexes
    DOCUMENT_BUILDS ||--o{ DOCUMENT_CHUNKS : yields
    MESSAGES ||--o{ MESSAGE_SOURCES : cites
    DOCUMENT_CHUNKS ||--o{ MESSAGE_SOURCES : supports
```

首期固定一个部署向量维度 D，在迁移时写成实际整数，入库检查数量、维度、有限值及余弦距离所需的非零范数。相同维度的不同模型仍使用独立空间；跨维度切换返回 422，须单独设计表迁移。列表索引采用 (scope,created_at,id)，任务索引覆盖可领取状态和 next_run_at，全文列建 GIN。试点先测精确向量检索；引入 HNSW 前在小项目、严格过滤条件下与精确结果比较召回和延迟。参考 [pgvector 过滤与索引说明](https://github.com/pgvector/pgvector#filtering)。

## 5. 导入、重试、制度更新与删除

1. **接收。** API 先鉴权和校验配额，再限流式接收 PDF、DOCX、TXT 或 Markdown，单文件上限 20 MiB。服务端生成对象键，按类型同时验证扩展名、结构和实际内容；纯文本检查编码和二进制内容。文件进入私有隔离区，计算 SHA-256，不跨租户做可观测去重。解析器在无外网、受限 CPU/内存/时长的进程运行；限制解包总量、页数和嵌套，查毒不可用时文件继续隔离。参考 [OWASP 文件上传指南](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html)。
2. **提交。** 原件持久写入后，在同一 DB 事务写版本、预期版本指针、任务、幂等结果和审计，再返回 202。请求指纹覆盖文件摘要、显示名和目标；相同操作同键同指纹重放原结果，同键异参 409。并发命中唯一键时读取获胜事务结果。初始保留 24 小时，超窗用户先查任务。DB 提交失败时不发布文件，按对象清单和引用对账清除超过 24 小时的孤儿；存储失败不创建可领取任务。
3. **领取。** 任务 queued → running → succeeded/failed/cancelled。短事务用 FOR UPDATE SKIP LOCKED 领取到期任务，递增 epoch 与尝试数；租约初值 90 秒、每 30 秒续约，解析与模型调用在事务外。Worker 崩溃后可接管过期任务，接管者分配新 build；旧 Worker 所有写入和发布校验 job、epoch、有效租约。临时错误退避加抖动，最多 3 次；格式错误、配额策略拒绝或扫描不通过记录稳定错误码，分别引导更换文件、调整配置或复核。手动 retry 只创建目标失败任务的新一轮尝试。
4. **发布。** 文本切片和向量只写 staging build。正常发布时锁知识库和文档，核验文档有效、目标仍为 desired_version、代次仍对应该知识库、数量/定位/向量均通过。原子选中 build 并切换 published_version。迟到任务标记 cancelled；新版本处理失败时保留此前发布指针。UI 分别显示“正在使用 v1”和“v2 处理失败”，绝不以最近任务状态代替文档可用性。
5. **重建。** 同维度换模型、分词或切片策略时，创建影子 generation，记录已发布版本清单和变更水位；重建期间继续从原代次读。切换前在同一知识库锁内核对所有当前已发布版本、补放新增/删除，覆盖不全则释放锁补建再校验。评测合格且覆盖完整时一次切换 active_generation。保留上代至回退窗结束；回切也要核验当前版本覆盖，缺项先补齐。聊天模型变更无需重建。
6. **撤下。** 删除在事务中立刻设置 tombstone、撤销相关任务并入清理队列；查询、来源读取与发布均检查 tombstone。历史回答含派生内容：读取时按 message_sources 检查，只要任一依赖已撤下，整条答复与摘录隐藏，显示“来源已撤下”。清理程序先擦除/失效派生正文，再去除引用内容、切片和原件；先将来源转换为不含正文的墓碑标识并解除对应活动外键，再物理清理；保留无正文的审计及来源标识。替换版本时旧引用显示“历史版本”及版本号，保留期限内仅授权用户可回看。备份恢复后按独立删除台账重新应用已生效撤下操作，再开放访问。

## 6. 检索、回答与代码契约

首期用本地、版本固定的中文分词器和汽车词典，同时处理问题与正文，保留车型、料号、连字符和年份的规范化词项。例如“过户材料”“AM-X7”和“2026款”都进回归集。词项支路用 PostgreSQL simple 配置接收已切分词项，按 ts_rank_cd 排名；向量支路用知识库当前空间做余弦近邻查询。两支均限定同一 scope、知识库、有效文档、已发布版本和当前代次选中的 build。初始各取 20 项，按 chunk 去重，用 RRF 分数 Σ 1/(60+排名) 融合，缺席支路贡献 0。切片初值 500–800 tokens、重叠 80–120。可选重排后取 top_k 个片段，并按模型上下文预算截断。参数、词典、提示模板及模型修订随评测记录归档。

上下文标记 chunk 和版本，文档只作为证据。服务端按当次已授权候选生成引用白名单，解析模型返回的证据编号并核对定位、摘录及业务断言；编号有效仍需评测答案是否受证据支持。证据不足、关键结论冲突或引用核验失败时返回 insufficient_evidence，提供业务上可理解的说明。供应商不可用走服务错误。普通 JSON 一次返回；外部调用前及落库/返回前在新事务内复核成员身份、文件可见性及版本指针。若查询中途新版本发布，舍弃旧结果并重取一次，仍冲突返回 409 SOURCE_CHANGED。数据撤权后的会话历史、下载和引用继续实时鉴权。

**后端边界示例。** 下列为服务协议，时间预算由调用方统一分配。模型返回用量可缺失，缺失进入待核算状态。适配器对超时、限流、鉴权、无效响应暴露稳定的内部异常。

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
```

网关只允许从当前授权配置解析适配器，后台入库用绑定 job_id、lease_epoch、scope 的任务主体调用同一外发策略；网关把已授权任务映射为专用服务身份并保留原操作者，禁止沿用上传者的会话令牌。rerank 返回输入下标，调用方校验唯一性和范围。问答用例接收服务端构造的 ProjectScope、路径 kb_id 和经过校验的 QueryBody；不得把请求正文直接反序列化为授权上下文。

**前端契约示例。** 正式实现由 OpenAPI 生成；UUID 在 JSON 中为字符串。request_id 仅出现于信封。引用位置信息使用显式 null。

```typescript
type ApiResult<T> = { data: T; request_id: string };
type ApiError = { error: { code: string; message: string }; request_id: string };
type QueryBody = { question: string; top_k?: number; conversation_id?: string };
type Citation = {
  document_id: string; document_name: string; version_id: string; version_no: number;
  chunk_id: string; page_start: number | null; page_end: number | null;
  section: string | null; excerpt: string;
};
type EvidenceAnswer =
  | { status: "answered"; answer: string; citations: [Citation, ...Citation[]] }
  | { status: "insufficient_evidence"; answer: string; citations: [] };
type QueryData = EvidenceAnswer & { conversation_id: string; message_id: string };
type Page<T> = { items: T[]; next_cursor: string | null };
type UploadReceipt = { document_id: string; version_id: string; job_id: string };
```

## 7. REST API 与客户端行为

统一前缀 /api/v1。下表 T 表示 /tenants/{tenant_id}，P 表示 T/projects/{project_id}，K 表示 P/knowledge-bases/{kb_id}，D 表示 K/documents/{document_id}。所有标识为 UUID，服务端从已授权父级向下定位；短路径 /documents/{id} 和 /jobs/{id} 不对外发布。200/201/202 使用 ApiResult，204 无响应体；分页采用 Page。时间和 ID 共同形成稳定游标，游标绑定 scope 和筛选，page_size 默认 20、上限 100。列表在授权过滤后分页。成功和失败均回传 X-Request-ID。

| 方法和路径 | 输入 → 返回 | 权限及写入语义 |
|---|---|---|
| POST /auth/login、POST /auth/refresh | 邮箱及密码或刷新 Cookie → 200 access_token、expires_in、user 和供 Cookie 写操作使用的 CSRF token | 登录限速；刷新轮转 |
| POST /auth/logout、GET /auth/me | 当前会话 → 204；或 200 用户及租户关系 | 注销当前会话族 |
| GET /tenants；GET T/projects；GET P | 授权租户/项目 Page 或项目详情 → 200 | 管理元数据或项目成员范围 |
| POST T/projects | name、description、initial_admin_user_id → 201 项目 | 租户管理；创建项目、首位管理员和审计同事务 |
| GET T/members；PUT/DELETE T/members/{user_id} | 成员 Page；对已有账号设置 role/status → 200；撤销 → 204 | 按 §3 管理层级；移除租户成员同步失效项目关系 |
| GET P/members；PUT/DELETE P/members/{user_id} | 成员 Page；role/status → 200；撤销 → 204 | 按 §3 项目成员任免规则 |
| GET P/model-profiles；POST /platform/model-profiles/{id}/test | 许可模型摘要 Page；探测 → 200 状态、延迟、脱敏错误 | 项目成员；探测仅平台管理员 |
| GET/PUT P/ai-settings | 读取或写入 chat_model_profile_id、可空 reranker_profile_id → 200 配置和 revision | 读取需成员，修改需项目管理员；仅允许兼容且获批配置 |
| POST/GET P/knowledge-bases；GET K | name、description、embedding_model_profile_id → 201；列表或详情 → 200 | 创建需项目管理员；首代空间与知识库原子初始化 |
| POST K/documents；POST D/versions | multipart file、可选 display_name → 202 UploadReceipt | 项目管理员/操作员；要求 Idempotency-Key；追加版本需 If-Match |
| GET K/documents、GET D、GET D/versions | 文档 Page、状态详情、版本 Page → 200 | 读取者；详情同时含 published_version、desired_version、最近任务摘要、revision |
| GET P/jobs/{job_id}；POST P/jobs/{job_id}/retry | 状态、attempts、error_code 或新任务回执 → 200/202 | 项目管理员/操作员；retry 校验目标仍有效并要求幂等键 |
| DELETE D | If-Match → 204 | 项目管理员；撤下后重复删除仍为 204，归属不符 404 |
| POST K/index-rebuilds | embedding_model_profile_id、pipeline_version → 202 job_id | 项目管理员；幂等，目标维度不兼容 422；进度经项目任务接口 |
| POST K/query | QueryBody → 200 QueryData | 分析员/项目管理员；question 为 1–2000 字符，top_k 为 1–10、默认 5；未传会话时新建；首期每次基于当前问题检索 |
| GET K/conversations；GET K/conversations/{id}/messages | 私有会话或消息 Page → 200 | 限会话本人和当前问答权限；来源已撤下时返回独立 message 状态 source_withdrawn，隐藏正文 |
| GET D/versions/{version_id}/chunks/{chunk_id} | 版本和定位 → 200 授权原文片段 | 验证同一文档、版本及 chunk，过期或已撤下返回 404 |
| GET T/audit-events；GET P/audit-events | action、时间范围、cursor → 200 Page | 租户管理事件和本项目事件分别授权 |
| GET /health/live、GET /health/ready | 无业务内容 → 200 或 503 | 仅受控探针收集详细诊断；ready 检查 DB、schema 及必要存储连接 |

成员及项目设置修改、文档追加版本和删除采用 ETag/revision 乐观锁，已存在资源用 If-Match，新增成员用 If-None-Match: *。缺少要求的条件头返回 428，不匹配返回 412；重复撤下的特例见表。创建知识库、创建项目支持客户端幂等键；作用域尚无项目时按租户、操作者、操作和目标命名空间建唯一键。问答要求客户端请求 UUID 作为 Idempotency-Key，同键并发返回 409 REQUEST_IN_PROGRESS，同键完成重放前复核最新权限和来源。同一请求仅写入一对问答消息和一份调用结算；远端是否执行不确定时记录 unknown，禁止后台盲目重发并承诺精确计费。

| HTTP | 稳定错误码示例 | 客户端动作 |
|---|---|---|
| 401 / 403 / 404 | SESSION_EXPIRED / ACTION_FORBIDDEN / RESOURCE_NOT_FOUND | 仅对过期令牌刷新一次；同范围已知动作权限不足提示无权限；不可见资源统一 404 |
| 409 / 412 / 428 | IDEMPOTENCY_CONFLICT、SOURCE_CHANGED / REVISION_MISMATCH / PRECONDITION_REQUIRED | 异参请求使用新键；版本冲突重新读取后由用户决定 |
| 413 / 415 / 422 | FILE_TOO_LARGE / UNSUPPORTED_MEDIA / INVALID_INPUT | 标明上限、支持格式或错误字段；不自动重试 |
| 429 / 503 / 504 | QUOTA_EXCEEDED / DEPENDENCY_UNAVAILABLE / DEADLINE_EXCEEDED | 可恢复限流返回 Retry-After；保留输入和 request_id，避免重复发送 |

例：操作员首次上传《拍卖交割手册》得到 HTTP 202 及 data.document_id、version_id、job_id。列表先显示“初版处理中”；Worker 发布后出现“可问答”。分析员进入该知识库，发送下例请求体，路径已确定知识库。真实响应中的 ID 均为 UUID。

```json
{"question":"模拟拍卖成交后由谁核验交割材料？","top_k":5}
```

```json
{
  "data": {
    "status": "answered",
    "answer": "模拟交割手册要求交割专员核验材料。",
    "conversation_id": "00000000-0000-4000-8000-000000000001",
    "message_id": "00000000-0000-4000-8000-000000000002",
    "citations": [{
      "document_id": "00000000-0000-4000-8000-000000000003",
      "document_name": "模拟拍卖交割手册.pdf",
      "version_id": "00000000-0000-4000-8000-000000000004",
      "version_no": 2, "chunk_id": "00000000-0000-4000-8000-000000000005",
      "page_start": 3, "page_end": 3, "section": "交割核验",
      "excerpt": "交割专员负责核验交割材料。"
    }]
  },
  "request_id": "req-example"
}
```

首期页面覆盖登录、租户/项目选择、知识库和版本管理、问答及引用、成员管理、模型选择和权限范围内的审计。上传区区分“已接收”“正在处理”“可检索”；拒答显示证据不足，依赖异常显示可重试时间及请求编号。支持键盘操作、表单错误文本和状态文字，颜色仅作辅助提示。

## 8. 模型、数据治理和成本

| 配置项 | 首期行为 |
|---|---|
| 端点与能力 | 平台按实例登记 DeepSeek、Qwen、Ollama、OpenAI 兼容端点；chat、embedding、rerank 按实测能力启用。固定 base URL、TLS/内网端点白名单和部署级凭证引用，关闭重定向或逐跳校验；运行用户不能提交任意 URL。Ollama 的内网例外精确到服务地址。 |
| 数据流向 | 每租户登记可用 profile、允许的数据分类与处理地域，项目只能收紧。上传向量化、查询向量化、重排、聊天四处调用均验证，覆盖全文片段、问题和元数据；外发默认关闭，许可被撤后立即停止新调用。切换模型需展示处理位置、能力和预算变化，审计变更人和生效版本。 |
| 密钥与传输 | 凭证由部署级密钥管理服务或开发环境注入，按环境及供应商隔离，前端和普通日志不含凭证或完整请求。密钥轮换采用新旧短暂重叠、探测、切换及撤销；数据库、对象和备份启用访问控制与静态加密。 |
| 限额 | 每租户设并发请求、日 token/金额和存储预算；调用前事务性预留可用量，结束后回填，失败/超时保留待对账记录；多副本共享限额。在线问答与导入分别限制并发，避免批量导入占尽资源。预算耗尽返回 429。 |
| 降级 | 外呼共用 25 秒问答总预算；仅明确未发送或供应商确认可重试的失败允许预算内退避。重排故障可回退 RRF 并记录模式；向量化/生成故障返回明确依赖错误。跨供应商回退默认关闭，启用前需同等数据许可、能力和预算。页面可显示降级状态。 |

**资料生命周期。** 五类模拟语料为拍卖、过户、保险、检测和客服 FAQ，每份标注虚构、业务负责人、适用项目和修订日期。项目管理员负责资料适用性与撤下；模拟试点中操作员提交已核定的资料，处理成功后系统自动发布；需双人审批的企业须在接入其正式制度前启用“待审批→获准发布”流程。首期只接受模拟资料。将来引入真实资料须由数据负责人明确使用目的、授权范围、分类、外部处理许可、保留期限及删除请求负责人，并用该企业数据重新评测。

**保留期试点初值。** 聊天正文 30 天、运行日志 30 天、元数据审计 180 天；撤下后 24 小时内清理在线原件和派生内容，备份保留 30 天后轮替。被替换的历史版本默认保留 30 天，超期引用显示“历史来源已到期”；无法追溯时按撤下策略隐藏相关答复。租户关闭先冻结访问，再提交可核对的清理清单。保留或法务冻结由指定责任人登记范围和到期日，冻结数据移入受限保管范围。上述数字待企业签署。限制普通应用修改/删除审计，管理写操作及成功审计同事务；失败操作写独立安全事件。审计读权限与日常研发分离。

## 9. 部署、可观测性与恢复

开发用 Compose 启动 frontend、backend、worker、postgres；API 与 Worker 通过同一个私有挂载卷访问文件，独立迁移命令负责升级。仿真模型可离线执行 CI。试点采用 Linux 容器、同源 TLS 反向代理、至少两个 API 实例、可独立重启的 Worker、具备备份的 PostgreSQL、共享的版本化私有对象存储。仅网关开放业务端口；模型出站通过受控出口。DB、对象存储和 IdP 的可用性分别列入值班依赖清单。若试点只能部署单节点，记录故障影响和实测恢复时间，由业务方接受后再放量。

| 观测点 | 初始试点目标与告警条件 | 负责人及动作 |
|---|---|---|
| 在线服务 | 按月，已授权有效问答返回 200（含有依据的拒答）占比 ≥99.5%；平台故障、超时和平台容量导致的限流计入失败。独立记录拒答率，防止全量拒答掩盖故障 | 应用值班；5 分钟内失败率 >5% 且至少 20 次请求触发告警，按 trace 区分检索、DB、模型 |
| 延迟 | 试点负载下普通列表 P95 ≤500 ms，问答端到端 P95 ≤12 s；从网关收请求到完整响应。分别记录模型、检索和全部请求的延迟 | 后端负责人；按查询计划、模型延迟、连接池等待定位 |
| 离线导入 | 记录最老待处理任务年龄、重试数、租约接管及每类文件耗时；最老任务 >10 分钟持续 5 分钟告警 | Worker 值班；检查配额、存储和租约，修复后按任务 ID 重试 |
| 数据与外发 | 跟踪归档延迟、备份年龄、清理超期、供应商失败/未知账单、外发策略拒绝；凭证异常或越权内容可见立即升级 | 平台值班和数据负责人；暂停问题 profile/项目入口，保全脱敏审计并核对影响范围 |

请求、job、build、模型调用贯穿统一 request_id/trace_id。结构化日志只记录资源标识、结果、模型修订、用量和耗时；日志权限受控，指标标签限定在路由模板、阶段、模型类别和错误类型，避免把租户 ID、文件名或原文用作高基数标签。发布记录列出实际告警接收人、替补和沟通渠道。

**联合备份与恢复。** 试点目标 RPO ≤15 分钟、RTO ≤4 小时。DB 做基础备份及连续 WAL 归档，监控归档延迟；原件写入启用版本和保留保护的对象存储，独立保存校验清单、安全变更台账和恢复所需配置/密钥引用。删除、禁用和撤权事务写 outbox，按单调序号复制到独立故障域；监控已复制水位。灾后若无法证明尾部完整，向身份源及数据负责人重新核定受影响范围，保持冻结直至核定完成。备份保存在独立故障域并限制恢复权限。每次试点放行前和其后每季度在隔离环境执行下列演练。参考 [PostgreSQL 连续归档与时间点恢复](https://www.postgresql.org/docs/current/continuous-archiving.html)。

1. 记录故障时刻与最后确认提交，关闭外呼和 Worker，选取 DB 与对象均有记录的共同恢复点。
2. 用基础备份及 WAL 恢复 DB，将对应对象版本映射到 storage_key；取得凭证并验证原件 SHA-256、当前发布指针、引用可读性、RLS 和待处理任务。
3. 回放恢复点之后的删除、用户禁用和撤权台账；对外部 IdP 重同步，作废既有会话；受影响作用域在核对完成前保持冻结。不得因数据库恢复倒退企业已作出的撤权决定。
4. 重新调度过期租约，执行登录、双租户隔离、问答和引用冒烟。记录丢失的已确认事务时间窗、从故障到业务可用的实测时长、缺失对象及修复人。超目标则改进并重演。

**发布与回退。** dev、staging、pilot/prod 分离配置及凭证；固定依赖、镜像摘要、数据库及扩展版本。流水线执行 lint/类型检查、单测、实际 PostgreSQL/pgvector + RLS 集成测试、OpenAPI 差异、前端构建、端到端及依赖/镜像扫描。用空库及上一版快照分别迁移。数据库变更采用 expand → 分批可重跑回填 → 切读/写 → 观察 → 后续版本收缩；在观察窗结束前保留旧列及旧应用读写兼容。仅一实例持迁移锁。先在一个试点项目启用新配置，比较错误、延迟、引用、用量；突破阈值撤销配置或回滚到上一镜像。遇不可逆写入先暂停写入并评估前滚修复，使用备份恢复须登记数据损失窗口并经业务负责人确认。

## 10. 可重复的验收与企业放行

使用固定随机种子创建两个模拟车企租户，每个至少两个项目，同名文档中写入不同的交割要求；同一项目再设两名分析员。评测仓保存数据集版本、原件哈希、标准证据集合、固定评测配置、运行环境、模型/提示词修订和逐题结果；对外报告使用模拟数据。每类角色至少包含允许和拒绝用例。

| 验收项 | 输入、操作与通过条件 |
|---|---|
| 隔离及撤权 | 直接 API、列表翻页、向量与关键词候选、模型出站桩、历史会话、引用、文件清理均覆盖；跨租户/项目命中和出站片段为 0，跨会话读取为 0。让用户在慢模型返回前被撤权，验证响应与消息落库被拦截。 |
| 发布一致性 | 同文件连续上传 v2/v3，令 v2 晚完成；v3 失败时 v1 仍可查，v3 成功后检索只命中 v3。强制 Worker 崩溃、租约过期、DB 提交失败及删除竞态，校验无双发布、无悬空可见切片、重复幂等键返回一致。 |
| 召回与问答 | 调参集与冻结验收题分开。冻结集至少 40 道可答题及 10 道无答案/冲突题，涵盖五类业务、中文同义词、车型料号、过期与更新。Recall@5 为每道可答题命中标准证据数/该题标准证据数的宏平均，目标 ≥0.80；可答题人工按标准要点计正确率 ≥80%；拒答正确率 ≥90%。 |
| 引用与真实性 | 验收有效文档下，每条返回引用均能由授权用户打开准确版本和位置，目标 100%；业务复核人逐条核验关键结论是否被原文支持，冲突由第二人裁决。报告分母、样本量及失败例；任一无权限披露即阻断。 |
| 四种适配器 | 对四类 provider 独立跑契约桩，覆盖超时、限流、能力缺失和无效输出；试点启用的每个实际 profile 另外做真实端点的合成数据探测。缺凭证的条目标为未验证并保持禁用。切换 chat 不改已有索引，换 embedding 必须重建并验证回退。 |
| 负载与成本 | 起测基线为 2 租户、4 项目、10 万切片、20 个在线并发用户和 2 个导入 Worker，混合负载 70% 列表/详情、30% 问答，同时导入文档。预热 5 分钟、计量 30 分钟，记录硬件、模型位置、吞吐、P95、错误率、每百问 token/费用；端到端目标见 §9。另用固定延迟模型桩定位本地开销。 |
| 运维 | 在 staging 用上一版数据升级并回退应用，执行独立环境联合恢复；归档恢复点、实际 RPO/RTO、删除/撤权回放和业务冒烟。备份成功提示不能替代恢复演练。 |

**一次业务验收示例。** A 租户操作员上传模拟手册 v1，分析员询问“由谁核验交割材料”并打开页码；更新为 v2 后同一问题应引用新岗位和版本。B 租户有同名手册但答案不同，检索和提交给模型的片段只能来自各自项目。管理员撤下 A 的手册后，重复提问应拒答，原聊天的派生答复被遮蔽。验收记录关联原件哈希、消息、任务和 request_id。

## 11. 开发顺序、交付物和决策人

以下按依赖安排，可据实际团队拆 PR。前一个里程碑的验收结果决定下一个里程碑能否放量。

| 序号 | 责任角色、开发范围 | 依赖 | 可交付和合并条件 |
|---|---|---|---|
| M0 | 技术负责人：仓库、目录、依赖锁、Compose、CI、配置样例 | 本设计 | 全新 Windows 环境按 README 启动；合成探针成功；记录锁定版本和撤销方式 |
| M1 | 后端/安全：迁移、认证、成员、RLS、审计、权限测试夹具 | M0 | 登录→选择项目→移除成员→立即失权可重复；空上下文及数据库写入隔离通过 |
| M2 | 后端/数据：文件存储、导入、版本、租约、原子发布与清理 | M1 | 先用固定向量桩走通导入；中断、重试、撤下和恢复用例全部通过 |
| M3 | 模型/检索：四类适配、用量、外发、中文检索、代次重建与评测 | M1；整合 M2 | provider 契约、索引切换、过滤召回与撤权用例可重跑 |
| M4 | 应用/前端：OpenAPI、问答、私有会话、引用、管理页 | M1；整合 M2/M3 | 浏览器内完成 §10 的业务场景，API/TS 无差异；失败态、拒答和授权切换正确 |
| M5 | 质量/运维及业务负责人：负载、恢复演练、业务验收、值班交接 | M2–M4 | 提交逐项实测报告、回滚记录、手册、值班联系人和已接受风险；签署试点范围 |

**交接资料。** 每次发布保存镜像/迁移/配置/评测版本、用户可见变化、已知问题、操作手册和上一可用版本。业务负责人维护模拟制度及金标准答案；技术负责人维护 ADR、权限矩阵、API 和迁移兼容；平台负责人维护凭证、告警、备份和恢复；测试负责人保存回归证据。成员可兼任，发布记录必须填实际姓名。

**需企业确认的事项。** 启动开发可采用上述模拟负载和默认参数。接入真实企业试点前，由业务负责人确认服务时段、容量、资料审批及保留期；安全负责人确认 IdP、外发供应商/地域和凭证策略；运维负责人确认部署故障域、预算、告警渠道及恢复目标。每项记录决定、负责人、日期、验证证据及复核时间。首期研发验收与真实企业数据准入分别签署。

**后续扩展条件。** OCR 先有脱敏票据、字段级金标准和人工复核队列；Text2SQL 先有带权限的只读业务视图、字段目录、查询预算与结果正确性评测；Agent 先有按用户授权的工具契约、执行审计和有副作用动作的审批机制。每项单独评估容量、故障隔离、数据流向和回退。
