# AutoMind 企业级汽车业务智能助手

## 技术设计修订版 v0.2

  项目         设计内容
  ------------ -----------------------------------------
  项目名称     AutoMind
  版本         v0.2
  状态         详细技术设计
  开发环境     Windows 11 + Docker Desktop
  前端         Vue 3 + TypeScript + Element Plus
  后端         Python + FastAPI
  数据库       PostgreSQL + pgvector
  AI 框架      自定义 RAG Pipeline；LangGraph 后期接入
  模型供应商   DeepSeek、Qwen、Ollama、OpenAI 兼容 API
  数据来源     完全模拟汽车业务数据
  架构         模块化单体 + 多租户 + 项目级权限

> 本文是 AutoMind v0.2 的设计基线。首期只实现完整的 RAG
> 垂直切片，但从第一阶段就落实多租户、项目级授权和模型适配边界。OCR、Text2SQL
> 和 Agent 按阶段扩展。

------------------------------------------------------------------------

# 1. 架构决策

## 1.1 最终架构

采用前后端分离、模块化单体架构，首期不拆分微服务。

``` text
                  AutoMind
                      |
          +-----------+-----------+
          |                       |
      Vue 3 前端               FastAPI
          |                       |
          |               认证与权限中心
          |                       |
          |               租户与项目管理
          |                       |
          |          +------------+------------+
          |          |            |            |
          |         RAG          OCR        Text2SQL
          |          |            |            |
          |          +------------+------------+
          |                       |
          |                  Agent 层
          |                 （后期接入）
          |                       |
          |                  模型适配层
          |                       |
          |          +------------+------------+
          |          |            |            |
          |       DeepSeek       Qwen       Ollama
          |          |            |            |
          |          +------ OpenAI 兼容接口 --+
          |                       |
          |                 数据存储层
          |                       |
          |              PostgreSQL + pgvector
          |                       |
          |                    文件存储
          |
          +-----------------------+
```

## 1.2 模块边界

  模块               职责                               首期是否开发
  ------------------ ---------------------------------- --------------
  `auth`             用户认证、令牌管理                 是
  `tenant`           企业租户管理                       是
  `project`          项目管理                           是
  `authorization`    RBAC、项目授权、资源访问检查       是
  `llm`              多模型适配与能力注册               是
  `knowledge_base`   知识库管理                         是
  `document`         文档上传、版本与处理状态           是
  `rag`              混合检索、上下文组装、生成和引用   是
  `audit`            操作审计                           是
  `ocr`              票据识别和字段提取                 否，第二阶段
  `text2sql`         自然语言数据库查询                 否，第三阶段
  `agent`            多工具工作流调度                   否，第四阶段

模块之间通过 Service 接口交互，不允许跨模块直接操作内部数据库实现。

## 1.3 三项核心架构约束

### 约束一：租户隔离

所有业务数据必须归属于一个 `tenant`。租户是企业级数据边界。

### 约束二：项目授权

知识库、文档、对话等项目业务数据必须归属于一个
`project`。用户必须通过服务端授权检查才能访问。

租户管理员可以管理租户和项目成员，但不会仅因为租户管理员身份就自动获得所有项目的知识库内容访问权；仍需加入对应项目。

### 约束三：模型解耦

业务代码不允许直接调用 DeepSeek、Qwen 等供应商 SDK，统一经过 Model
Adapter。供应商差异封装在适配器内部。

------------------------------------------------------------------------

# 2. 技术栈

  层次         技术                                用途
  ------------ ----------------------------------- ---------------------
  前端框架     Vue 3                               页面与组件
  前端语言     TypeScript                          类型约束
  UI           Element Plus                        企业管理界面
  状态管理     Pinia                               前端状态
  HTTP 请求    Axios                               API 请求
  后端         FastAPI                             REST API
  数据校验     Pydantic                            请求与响应模型
  ORM          SQLAlchemy 2                        数据库访问
  数据库       PostgreSQL                          业务数据
  向量检索     pgvector                            语义检索
  全文检索     PostgreSQL Full Text Search         BM25 风格的词项检索
  RAG          自定义 Pipeline                     控制检索和生成流程
  模型接入     Provider Adapter                    多模型切换
  Agent        LangGraph                           后续工作流编排
  OCR          PaddleOCR                           后续文档识别
  SQL 解析     SQLGlot                             后续 SQL 安全检查
  数据库迁移   Alembic                             Schema 版本管理
  部署         Docker Compose                      本地开发与演示
  测试         Pytest、HTTPX、Vitest、Playwright   自动化测试

首期不强制引入 Redis、消息队列或独立向量数据库。文档处理任务先使用
PostgreSQL 任务表和独立
Worker；待并发、缓存或异步任务规模提出明确需求后再评估引入 Redis。

------------------------------------------------------------------------

# 3. 数据库 ER 设计

## 3.1 核心实体关系图

``` mermaid
erDiagram
    TENANTS ||--o{ TENANT_MEMBERSHIPS : has
    USERS ||--o{ TENANT_MEMBERSHIPS : joins

    TENANTS ||--o{ PROJECTS : owns
    PROJECTS ||--o{ PROJECT_MEMBERSHIPS : has
    USERS ||--o{ PROJECT_MEMBERSHIPS : joins

    PROJECTS ||--o{ PROJECT_AI_SETTINGS : configures
    MODEL_PROFILES ||--o{ PROJECT_AI_SETTINGS : uses

    MODEL_PROFILES ||--o{ EMBEDDING_SPACES : provides
    EMBEDDING_SPACES ||--o{ KNOWLEDGE_BASES : indexes
    PROJECTS ||--o{ KNOWLEDGE_BASES : contains

    KNOWLEDGE_BASES ||--o{ DOCUMENTS : contains
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : versions
    DOCUMENT_VERSIONS ||--o{ DOCUMENT_CHUNKS : splits
    DOCUMENTS ||--o{ DOCUMENT_PROCESSING_JOBS : processes

    USERS ||--o{ CONVERSATIONS : creates
    CONVERSATIONS ||--o{ MESSAGES : contains

    USERS ||--o{ AUDIT_LOGS : performs
    PROJECTS ||--o{ AUDIT_LOGS : records
```

## 3.2 用户与租户

### `tenants`：企业租户

  字段           类型           说明
  -------------- -------------- --------------
  `id`           UUID           主键
  `name`         VARCHAR(128)   企业名称
  `slug`         VARCHAR(64)    企业唯一标识
  `status`       VARCHAR(20)    状态
  `created_at`   TIMESTAMP      创建时间

### `users`：用户

  字段              类型           说明
  ----------------- -------------- ----------
  `id`              UUID           用户 ID
  `email`           VARCHAR(255)   登录邮箱
  `username`        VARCHAR(64)    用户名
  `password_hash`   VARCHAR(255)   密码哈希
  `status`          VARCHAR(20)    账户状态
  `created_at`      TIMESTAMP      创建时间

约束： - `email` 唯一。 - 密码使用安全的密码哈希算法。 -
不保存明文密码。

### `tenant_memberships`：用户与租户关系

  字段          类型          说明
  ------------- ------------- ----------
  `id`          UUID          主键
  `tenant_id`   UUID          租户 ID
  `user_id`     UUID          用户 ID
  `role`        VARCHAR(32)   租户角色
  `status`      VARCHAR(20)   成员状态

唯一约束：`UNIQUE(tenant_id, user_id)`。

租户角色： - `tenant_owner` - `tenant_admin` - `tenant_member`

### `projects`：项目

  字段            类型           说明
  --------------- -------------- ----------
  `id`            UUID           项目 ID
  `tenant_id`     UUID           所属租户
  `name`          VARCHAR(128)   项目名称
  `description`   TEXT           项目描述
  `status`        VARCHAR(20)    项目状态
  `created_at`    TIMESTAMP      创建时间

建议增加复合唯一约束：`UNIQUE(tenant_id, id)`，用于复合外键约束。

### `project_memberships`：项目成员关系

  字段           类型          说明
  -------------- ------------- ----------
  `id`           UUID          主键
  `tenant_id`    UUID          租户 ID
  `project_id`   UUID          项目 ID
  `user_id`      UUID          用户 ID
  `role`         VARCHAR(32)   项目角色
  `status`       VARCHAR(20)   成员状态

唯一约束：`UNIQUE(project_id, user_id)`。

外键约束必须确保： - `project_id` 对应 `tenant_id` 下的真实项目。 -
`user_id` 必须是该 `tenant` 的有效成员。

## 3.3 权限矩阵

第一阶段采用 RBAC + 项目成员授权。

  权限           租户管理员       项目管理员   分析员   操作员   审计员
  -------------- ---------------- ------------ -------- -------- --------
  创建项目       是               否           否       否       否
  管理租户成员   是               否           否       否       否
  管理项目成员   是               是           否       否       否
  查看知识库     需项目成员身份   是           是       是       是
  上传文档       否               是           否       是       否
  删除文档       否               是           否       否       否
  RAG 问答       需项目授权       是           是       否       否
  修改模型配置   否               是           否       否       否
  查看审计记录   租户管理范围     项目范围     否       否       是

说明： - 租户角色与项目角色是不同授权维度。 -
具体接口必须按权限点进行检查，不应只比较角色字符串。 -
平台级管理权限与租户业务权限分开。 - 普通租户用户不得访问平台管理接口。

## 3.4 模型配置表

### `model_profiles`

保存模型配置元数据。

  字段                    类型           说明
  ----------------------- -------------- ----------------------------------------
  `id`                    UUID           主键
  `provider`              VARCHAR(32)    deepseek/qwen/ollama/openai_compatible
  `model_name`            VARCHAR(128)   模型名称
  `model_type`            VARCHAR(32)    chat/embedding/reranker/vision
  `base_url`              TEXT           API 地址
  `credential_ref`        VARCHAR(128)   服务端密钥引用
  `capabilities`          JSONB          能力列表
  `embedding_dimension`   INTEGER        向量维度
  `enabled`               BOOLEAN        是否启用
  `created_at`            TIMESTAMP      创建时间

安全要求： - API Key 不允许保存在数据库普通字段中。 - `credential_ref`
只引用服务端环境变量或密钥管理系统中的密钥。 -
前端只接收安全的模型元数据，不接收 API Key 和 `credential_ref`。 -
首期通过环境变量初始化模型配置，后续再开发安全的密钥管理界面。

### `embedding_spaces`

  字段                 类型           说明
  -------------------- -------------- -------------------------
  `id`                 UUID           主键
  `model_profile_id`   UUID           Embedding 模型配置
  `model_name`         VARCHAR(128)   模型名称快照
  `dimension`          INTEGER        向量维度
  `index_version`      INTEGER        索引版本
  `status`             VARCHAR(20)    active/building/retired
  `created_at`         TIMESTAMP      创建时间

约束： - 每个知识库必须绑定一个 `embedding_space`。 -
不同维度的向量不能直接混合检索。 - 更换 Embedding
模型时必须重新生成向量。 - 首期使用统一的 pgvector
向量维度配置；模型切换必须满足维度约束。 -
不同维度并行索引作为后续扩展。

### `project_ai_settings`

  字段                      类型        说明
  ------------------------- ----------- ------------
  `project_id`              UUID        项目 ID
  `tenant_id`               UUID        租户 ID
  `chat_model_profile_id`   UUID        对话模型
  `reranker_profile_id`     UUID        重排序模型
  `updated_at`              TIMESTAMP   修改时间

知识库单独绑定
`embedding_space`，避免项目更换聊天模型时影响历史向量数据。

## 3.5 知识库数据表

### `knowledge_bases`

  字段                   类型           说明
  ---------------------- -------------- ------------
  `id`                   UUID           主键
  `tenant_id`            UUID           租户
  `project_id`           UUID           项目
  `name`                 VARCHAR(128)   知识库名称
  `description`          TEXT           描述
  `embedding_space_id`   UUID           向量空间
  `status`               VARCHAR(20)    状态
  `created_at`           TIMESTAMP      创建时间

### `documents`

  字段                  类型           说明
  --------------------- -------------- --------------
  `id`                  UUID           文档 ID
  `tenant_id`           UUID           租户
  `project_id`          UUID           项目
  `knowledge_base_id`   UUID           知识库
  `filename`            VARCHAR(255)   原始文件名
  `storage_key`         TEXT           文件存储标识
  `file_type`           VARCHAR(20)    文件类型
  `file_size`           BIGINT         文件大小
  `checksum`            VARCHAR(64)    SHA256
  `status`              VARCHAR(20)    处理状态
  `created_at`          TIMESTAMP      创建时间

文档状态： - `pending` - `processing` - `indexed` - `failed` - `deleted`

### `document_versions`

  字段            类型          说明
  --------------- ------------- ----------
  `id`            UUID          版本 ID
  `tenant_id`     UUID          租户
  `project_id`    UUID          项目
  `document_id`   UUID          文档 ID
  `version_no`    INTEGER       版本号
  `checksum`      VARCHAR(64)   内容哈希
  `created_at`    TIMESTAMP     创建时间

唯一约束：`UNIQUE(document_id, version_no)`。

### `document_chunks`

  字段                    类型        说明
  ----------------------- ----------- ------------
  `id`                    UUID        Chunk ID
  `tenant_id`             UUID        租户
  `project_id`            UUID        项目
  `document_version_id`   UUID        文档版本
  `chunk_index`           INTEGER     切片序号
  `content`               TEXT        切片内容
  `token_count`           INTEGER     Token 数量
  `page_start`            INTEGER     起始页
  `page_end`              INTEGER     结束页
  `heading`               TEXT        标题路径
  `metadata`              JSONB       扩展元数据
  `content_tsv`           TSVECTOR    全文检索
  `embedding`             VECTOR(D)   向量

唯一约束：`UNIQUE(document_version_id, chunk_index)`。

全文检索使用 GIN 索引；向量检索根据向量空间建立适当的索引。`D`
是部署时确定的向量维度，不是可直接写入 PostgreSQL 的字面类型参数。

## 3.6 任务、会话和审计表

### `document_processing_jobs`

  字段              类型          说明
  ----------------- ------------- ----------
  `id`              UUID          任务 ID
  `tenant_id`       UUID          租户
  `project_id`      UUID          项目
  `document_id`     UUID          文档
  `status`          VARCHAR(20)   任务状态
  `attempts`        INTEGER       重试次数
  `error_message`   TEXT          错误信息
  `started_at`      TIMESTAMP     开始时间
  `finished_at`     TIMESTAMP     结束时间

任务状态：`queued`、`running`、`succeeded`、`failed`、`cancelled`。

首期使用 PostgreSQL 任务表和独立 Worker，通过 `FOR UPDATE SKIP LOCKED`
获取任务。任务处理必须支持幂等，失败时不能留下半套可检索数据。

### `conversations`

  字段           类型           说明
  -------------- -------------- ----------
  `id`           UUID           会话 ID
  `tenant_id`    UUID           租户
  `project_id`   UUID           项目
  `user_id`      UUID           用户
  `title`        VARCHAR(255)   标题
  `created_at`   TIMESTAMP      创建时间

### `messages`

  字段                 类型          说明
  -------------------- ------------- ----------------
  `id`                 UUID          消息 ID
  `conversation_id`    UUID          会话
  `role`               VARCHAR(20)   user/assistant
  `content`            TEXT          消息内容
  `citations`          JSONB         引用来源
  `model_profile_id`   UUID          使用的模型
  `created_at`         TIMESTAMP     创建时间

### `audit_logs`

  字段              类型           说明
  ----------------- -------------- ------------
  `id`              UUID           日志 ID
  `tenant_id`       UUID           租户
  `project_id`      UUID           项目
  `user_id`         UUID           操作人
  `action`          VARCHAR(128)   操作类型
  `resource_type`   VARCHAR(64)    资源类型
  `resource_id`     UUID           资源 ID
  `request_id`      VARCHAR(64)    请求 ID
  `result`          VARCHAR(20)    操作结果
  `metadata`        JSONB          事件元数据
  `created_at`      TIMESTAMP      时间

审计日志禁止保存 API Key、密码、完整敏感凭证和不必要的敏感内容。

## 3.7 数据完整性与 RLS 要求

1.  所有项目业务表包含 `tenant_id` 和 `project_id`。
2.  重要关系使用复合外键，避免跨租户关联。
3.  所有查询在应用层执行租户和项目授权过滤。
4.  PostgreSQL 使用 RLS 作为纵深防护。
5.  每个请求在事务内设置
    `app.user_id`、`app.tenant_id`、`app.project_id`。
6.  事务结束后自动清理上下文，避免连接池上下文污染。
7.  RLS
    策略应使用非表所有者的应用数据库角色验证；应用运行账户不能拥有绕过
    RLS 的权限。
8.  文档删除采用软删除，并提供受控的文件清理任务。

------------------------------------------------------------------------

# 4. Python 核心接口契约

## 4.1 后端目录结构

``` text
backend/app/
├── api/
│   └── v1/
├── core/
│   ├── config.py
│   ├── database.py
│   ├── logging.py
│   └── exceptions.py
├── auth/
├── tenants/
├── projects/
├── authorization/
├── models/
├── schemas/
├── repositories/
├── services/
├── llm/
│   ├── base.py
│   ├── registry.py
│   ├── factory.py
│   └── providers/
│       ├── deepseek.py
│       ├── qwen.py
│       ├── ollama.py
│       └── openai_compatible.py
├── knowledge_base/
├── document/
├── rag/
├── ocr/
├── text2sql/
├── agent/
├── audit/
└── tests/
```

## 4.2 模型接口

采用 Python Protocol 定义统一接口。

### ChatModel

``` python
from typing import Protocol, Sequence
from dataclasses import dataclass


@dataclass
class ChatMessage:
    role: str
    content: str


@dataclass
class ChatResult:
    content: str
    model: str
    usage: dict


class ChatModel(Protocol):

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        temperature: float = 0.2,
        max_tokens: int = 2048
    ) -> ChatResult:
        ...
```

### EmbeddingModel

``` python
from typing import Protocol


class EmbeddingModel(Protocol):

    async def embed_documents(
        self,
        texts: list[str]
    ) -> list[list[float]]:
        ...

    async def embed_query(
        self,
        text: str
    ) -> list[float]:
        ...

    @property
    def dimension(self) -> int:
        ...
```

### Reranker

``` python
from typing import Protocol


class Reranker(Protocol):

    async def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int
    ) -> list[dict]:
        ...
```

没有配置 Reranker 时，系统允许关闭该步骤，不影响基本 RAG 流程。

## 4.3 模型工厂

``` python
class ModelFactory:

    def get_chat_model(
        self,
        profile_id: str
    ) -> ChatModel:
        ...

    def get_embedding_model(
        self,
        profile_id: str
    ) -> EmbeddingModel:
        ...

    def get_reranker(
        self,
        profile_id: str
    ) -> Reranker:
        ...
```

工厂必须检查： - 模型是否存在。 - 模型是否启用。 -
模型是否具备所需能力。 - 凭证是否可用。 - 超时和连接状态。

业务模块不得自行构造供应商 SDK。

## 4.4 权限上下文

``` python
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class AuthorizationContext:
    user_id: UUID
    tenant_id: UUID
    project_id: UUID
    tenant_role: str
    project_role: str
    permissions: frozenset[str]
```

权限上下文由认证中间件和授权服务共同构建。禁止从请求 Body 中直接读取
`tenant_id` 来决定访问权限。

## 4.5 RAG 服务接口

``` python
from dataclasses import dataclass


@dataclass
class RagCitation:
    document_id: str
    document_name: str
    chunk_id: str
    page_start: int | None
    page_end: int | None
    excerpt: str


@dataclass
class RagResponse:
    answer: str
    citations: list[RagCitation]
    grounded: bool
    request_id: str


class RagService:

    async def query(
        self,
        context: AuthorizationContext,
        question: str,
        knowledge_base_id: str,
        top_k: int = 5
    ) -> RagResponse:
        ...
```

RAG 服务必须执行： 1. 权限验证。 2. 知识库归属验证。 3. Embedding 查询。
4. 混合检索。 5. RRF 融合。 6. 可选 Reranker。 7. 上下文组装。 8. LLM
生成。 9. 引用校验。 10. 返回结果。

------------------------------------------------------------------------

# 5. TypeScript 前端接口契约

## 5.1 统一 API 响应

``` typescript
export interface ApiResponse<T> {
  data: T;
  request_id: string;
}

export interface ApiError {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
  request_id: string;
}
```

## 5.2 用户、租户和项目类型

``` typescript
export interface User {
  id: string;
  username: string;
  email: string;
}

export interface Tenant {
  id: string;
  name: string;
  role: string;
}

export interface Project {
  id: string;
  tenant_id: string;
  name: string;
  description?: string;
  role: string;
}
```

## 5.3 文档类型

``` typescript
export type DocumentStatus =
  | "pending"
  | "processing"
  | "indexed"
  | "failed"
  | "deleted";

export interface Document {
  id: string;
  filename: string;
  file_type: string;
  file_size: number;
  status: DocumentStatus;
  created_at: string;
}
```

## 5.4 RAG 类型

``` typescript
export interface RagQueryRequest {
  knowledge_base_id: string;
  question: string;
  top_k?: number;
}

export interface RagCitation {
  document_id: string;
  document_name: string;
  chunk_id: string;
  page_start?: number;
  page_end?: number;
  excerpt: string;
}

export interface RagQueryResponse {
  answer: string;
  citations: RagCitation[];
  grounded: boolean;
  request_id: string;
}
```

## 5.5 模型配置类型

``` typescript
export type ModelProvider =
  | "deepseek"
  | "qwen"
  | "ollama"
  | "openai_compatible";

export interface ModelProfile {
  id: string;
  provider: ModelProvider;
  model_name: string;
  model_type: string;
  capabilities: string[];
  enabled: boolean;
}

export interface ProjectAISettings {
  chat_model_profile_id: string;
  reranker_profile_id?: string;
}
```

前端只接收安全的模型元数据，不接收 API Key 和 `credential_ref`。

## 5.6 Axios 客户端

``` typescript
import axios from "axios";

export const api = axios.create({
  baseURL: "/api/v1",
  timeout: 30000
});

api.interceptors.request.use((config) => {
  // 注入访问令牌
  // 不从普通用户输入构造租户权限
  return config;
});
```

前端项目切换只代表选择操作上下文，不能作为授权依据。每次请求均由后端重新验证权限。

------------------------------------------------------------------------

# 6. REST API 详细定义

统一前缀：`/api/v1`。

统一错误结构：

``` json
{
  "error": {
    "code": "PROJECT_ACCESS_DENIED",
    "message": "无权访问该项目",
    "details": {}
  },
  "request_id": "req_xxx"
}
```

## 6.1 认证接口

### `POST /auth/login`

用户登录。

请求：

``` json
{
  "email": "demo@automind.local",
  "password": "示例密码"
}
```

响应：

``` json
{
  "access_token": "jwt_token",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "user_uuid",
    "username": "demo"
  }
}
```

刷新令牌采用 HttpOnly Cookie，避免存储在普通 JavaScript 可访问的位置。

### `POST /auth/refresh`

刷新访问令牌。

### `POST /auth/logout`

注销当前会话并使刷新令牌失效。

### `GET /auth/me`

获取当前用户信息和租户成员关系。

权限：已登录用户。

## 6.2 租户与项目接口

### `GET /tenants`

获取当前用户可访问的租户。

### `POST /tenants/{tenant_id}/projects`

创建项目。

权限：`tenant_owner`、`tenant_admin`。

请求：

``` json
{
  "name": "汽车拍卖业务演示项目",
  "description": "AutoMind 模拟汽车业务"
}
```

### `GET /tenants/{tenant_id}/projects`

获取有权查看的项目列表。

### `GET /tenants/{tenant_id}/projects/{project_id}`

获取项目详情。后端必须验证： - `tenant_id` 是否存在。 - `project_id`
是否属于该 tenant。 - 当前用户是否有权访问项目。

## 6.3 模型配置接口

### `GET /model-profiles`

获取已启用的模型配置。

响应：

``` json
{
  "items": [
    {
      "id": "model_001",
      "provider": "deepseek",
      "model_name": "配置的聊天模型",
      "model_type": "chat",
      "capabilities": ["chat"],
      "enabled": true
    }
  ]
}
```

### `POST /model-profiles/{id}/test`

测试模型连接。

权限：平台管理员。

返回连接状态、延迟和非敏感错误信息。

### `PUT /tenants/{tenant_id}/projects/{project_id}/ai-settings`

修改项目模型设置。

权限：`project_admin`。

请求：

``` json
{
  "chat_model_profile_id": "model_001",
  "reranker_profile_id": "model_003"
}
```

后端验证模型能力和配置有效性。

## 6.4 知识库接口

### `POST /tenants/{tenant_id}/projects/{project_id}/knowledge-bases`

创建知识库。

请求：

``` json
{
  "name": "汽车拍卖业务知识库",
  "description": "汽车拍卖和交易业务规则",
  "embedding_model_profile_id": "embedding_001"
}
```

响应：

``` json
{
  "id": "kb_001",
  "name": "汽车拍卖业务知识库",
  "status": "active"
}
```

### `GET /tenants/{tenant_id}/projects/{project_id}/knowledge-bases`

获取项目知识库列表。

### `GET /tenants/{tenant_id}/projects/{project_id}/knowledge-bases/{kb_id}`

获取知识库详情。

## 6.5 文档接口

### `POST /tenants/{tenant_id}/projects/{project_id}/knowledge-bases/{kb_id}/documents`

上传文档，使用 `multipart/form-data`。

  参数             类型     说明
  ---------------- -------- ----------
  `file`           File     文档文件
  `display_name`   String   显示名称

请求头：`Idempotency-Key: upload-unique-key`。

响应 HTTP 202：

``` json
{
  "document_id": "doc_001",
  "job_id": "job_001",
  "status": "pending"
}
```

权限：`project_admin`、`operator`。

初始限制： - 支持 PDF、DOCX、TXT、Markdown。 - 单文件最大 20 MB。 -
使用文件魔数检查真实格式。 - 文件名不能直接作为存储路径。 -
文件保存到非公开目录。

### `GET /tenants/{tenant_id}/projects/{project_id}/knowledge-bases/{kb_id}/documents`

获取文档列表，支持 `status`、`page_size`、`cursor`。

### `GET /documents/{document_id}`

获取文档详情和处理状态。

### `GET /jobs/{job_id}`

获取文档处理任务状态。

### `POST /documents/{document_id}/retry`

重新处理失败文档。

权限：`project_admin`、`operator`。

### `DELETE /documents/{document_id}`

软删除文档。

权限：`project_admin`。

## 6.6 RAG 问答接口

### `POST /tenants/{tenant_id}/projects/{project_id}/knowledge-bases/{kb_id}/query`

首期核心接口。

请求：

``` json
{
  "question": "车辆拍卖成交后需要办理哪些手续？",
  "top_k": 5
}
```

响应：

``` json
{
  "answer": "根据汽车拍卖业务手册，成交后需要...",
  "grounded": true,
  "citations": [
    {
      "document_id": "doc_001",
      "document_name": "汽车拍卖业务手册.pdf",
      "chunk_id": "chunk_001",
      "page_start": 5,
      "page_end": 6,
      "excerpt": "车辆成交后应按照业务流程..."
    }
  ],
  "request_id": "req_001"
}
```

权限：`project_admin`、`analyst`。

系统必须做到： - 仅检索当前用户有权访问的知识库。 -
仅使用当前知识库关联的 Embedding 空间。 -
引用必须能够对应真实文档和切片。 - 无相关证据时明确拒答。 -
不把其他租户的文档内容交给模型。

首期采用普通 JSON 响应，后续再增加 SSE 流式输出。

## 6.7 健康检查接口

### `GET /health/live`

判断服务进程是否存活。

### `GET /health/ready`

检查数据库和必要依赖是否就绪。

------------------------------------------------------------------------

# 7. 首期 RAG 处理流程

## 7.1 文档上传

``` text
Vue 上传文件
     |
     v
FastAPI 接收
     |
     v
身份和项目权限验证
     |
     v
文件类型和大小校验
     |
     v
文件存储
     |
     v
写入 documents
     |
     v
写入 processing_jobs
     |
     v
返回任务 ID
```

## 7.2 文档处理

``` text
Worker 获取任务
       |
       v
读取文件
       |
       v
解析 PDF / DOCX / TXT / Markdown
       |
       v
文本清洗
       |
       v
递归切片
       |
       v
生成 Embedding
       |
       v
写入 document_chunks
       |
       v
更新文档状态
       |
       v
indexed
```

建议初始切片参数： - Chunk Size：500--800 tokens。 - Chunk
Overlap：80--120 tokens。 - 向量召回数量：20。 - 最终上下文数量：5。 -
RRF 参数 k：60。

这些是初始实验参数，需通过评估集调整，不是最终效果承诺。

任务必须支持幂等；失败不能留下半套可检索数据。

## 7.3 RAG 查询

``` text
用户提问
   |
   v
身份认证
   |
   v
项目权限验证
   |
   v
生成 Query Embedding
   |
   +------ BM25 检索
   |
   +------ Vector 检索
   |
   v
RRF 排序融合
   |
   v
Reranker（可选）
   |
   v
上下文构建
   |
   v
LLM 生成
   |
   v
引用验证
   |
   v
返回答案
```

RRF 公式：

\[ RRF(d)=`\sum`{=tex}\_{r`\in `{=tex}R}`\frac{1}{k+rank_r(d)}`{=tex} \]

其中 `k` 初始取 60。

------------------------------------------------------------------------

# 8. 模拟汽车业务数据设计

首期完全使用模拟数据，不使用未经授权的企业资料或真实客户数据。

## 8.1 模拟业务文档

  文档               内容
  ------------------ ------------------------
  汽车拍卖业务手册   拍卖流程、竞价规则
  车辆过户操作指南   模拟过户流程和材料
  汽车保险业务手册   模拟保险办理流程
  车辆检测规范       外观、内饰、发动机检测
  客户服务 FAQ       常见业务问题

每份文档首页明确注明：

> 本文件为 AutoMind
> 软件演示用虚构业务资料，不代表真实企业制度、法律法规或保险合同。

## 8.2 测试问题集

建立 30--50 条标准问题，每条包含标准答案、证据文档和引用位置。

  编号   问题类型   问题
  ------ ---------- ----------------------------------
  Q001   拍卖流程   车辆如何参与拍卖？
  Q002   拍卖流程   成交后如何办理手续？
  Q003   过户       过户需要哪些模拟材料？
  Q004   检测       车辆外观检查包含哪些内容？
  Q005   保险       保险单包含哪些重要字段？
  Q006   边界       系统没有提供某项业务规则怎么办？
  Q007   权限       其他项目的文档是否可以查询？

另设无答案问题，测试系统是否能够拒答。

------------------------------------------------------------------------

# 9. 前端页面设计

采用 Vue 3 + TypeScript + Element Plus。

``` text
AutoMind
│
├── 登录页面
│
├── 工作台
│   ├── 系统概览
│   └── 业务统计
│
├── 智能知识库
│   ├── 文档管理
│   ├── 文档上传
│   └── 智能问答
│
├── 智能文档识别（后续）
│   ├── 文件上传
│   ├── 识别任务
│   └── 人工审核
│
├── 数据分析（后续）
│   ├── 自然语言查询
│   ├── SQL 查看
│   └── 统计图表
│
├── 智能助手（后续）
│   ├── 对话窗口
│   └── 工具执行记录
│
└── 系统管理
    ├── 用户管理
    ├── 权限管理
    ├── 模型配置
    └── 审计日志
```

首期前端只实现登录、租户/项目选择、工作台、知识库管理、文档上传和 RAG
对话。

------------------------------------------------------------------------

# 10. 安全设计

## 10.1 身份认证

-   JWT 短期访问令牌。
-   安全密码哈希。
-   令牌过期和刷新。
-   刷新令牌采用 HttpOnly Cookie，并配置合适的 SameSite、Secure 属性和
    CSRF 防护。
-   接口级权限校验。

## 10.2 数据安全

-   租户隔离。
-   项目隔离。
-   文件类型白名单。
-   文件大小限制。
-   文件魔数检查。
-   敏感信息脱敏。
-   数据库最小权限。
-   上传文件不直接公开访问。

## 10.3 Prompt Injection 防护

文档内容和用户输入均视为不可信数据。

防护措施： 1. 明确区分系统指令和检索内容。 2. 不执行文档中包含的指令。
3. 工具权限由后端决定。 4. 不允许模型自行扩大数据访问范围。 5.
敏感操作增加确认机制。 6. 记录异常工具调用。 7.
对模型输出进行结构和引用校验。

## 10.4 Text2SQL 安全（后续阶段）

-   SQL AST 校验。
-   只读数据库账户。
-   表和字段白名单。
-   查询行数限制。
-   查询超时。
-   禁止多语句执行。

## 10.5 审计

记录用户身份、项目范围、操作类型、请求
ID、模型名称、工具调用、操作结果和时间。

避免在日志中记录明文密钥和不必要的敏感信息。

------------------------------------------------------------------------

# 11. Windows 11 开发与 Docker 部署

## 11.1 开发环境

建议安装： - Windows 11 - Docker Desktop - WSL2 - Git - VS Code - Python
3.12 - Node.js LTS

建议把代码放在 WSL2 Linux 文件系统中进行开发，减少 Windows
与容器之间的文件读写性能问题。

## 11.2 首期 Docker Compose 服务

  服务         用途
  ------------ -----------------------
  `frontend`   Vue 前端
  `backend`    FastAPI
  `postgres`   PostgreSQL + pgvector
  `worker`     文档处理 Worker

后续按需增加： - `redis`：缓存和任务队列。 - `minio`：对象存储。

开发环境和生产环境密钥必须分开管理。`.env` 文件不得提交到 Git。

------------------------------------------------------------------------

# 12. 首期开发任务清单

首期目标：实现一个具有多租户和项目隔离能力的完整 RAG 知识库。

## P0：项目初始化

-   [ ] 创建 Git 仓库。
-   [ ] 创建 AutoMind 目录。
-   [ ] 配置 Python 3.12。
-   [ ] 配置 Node.js LTS。
-   [ ] 配置 Docker Desktop。
-   [ ] 配置 `.gitignore`。
-   [ ] 配置 `.env.example`。
-   [ ] 编写 README。

**验收：** 开发环境能够正常启动。

## P1：基础设施

-   [ ] 编写 Dockerfile。
-   [ ] 编写 Docker Compose。
-   [ ] 配置 PostgreSQL + pgvector。
-   [ ] 配置数据库持久化卷。
-   [ ] 配置后端容器。
-   [ ] 配置前端容器。
-   [ ] 配置健康检查。

**验收：** 执行 Docker Compose 后，前后端和数据库能够正常运行。

## P2：数据库和权限

-   [ ] 配置 SQLAlchemy 2。
-   [ ] 配置 Alembic。
-   [ ] 创建 tenants。
-   [ ] 创建 users。
-   [ ] 创建 tenant_memberships。
-   [ ] 创建 projects。
-   [ ] 创建 project_memberships。
-   [ ] 实现权限中间件。
-   [ ] 实现 PostgreSQL RLS。
-   [ ] 编写跨租户、跨项目隔离测试。

**验收：** 不同租户、不同项目的用户无法访问未授权数据。

## P3：模型适配

-   [ ] 定义 ChatModel。
-   [ ] 定义 EmbeddingModel。
-   [ ] 定义 Reranker。
-   [ ] 定义 ModelFactory。
-   [ ] 实现 DeepSeek Adapter。
-   [ ] 实现 Qwen Adapter。
-   [ ] 实现 Ollama Adapter。
-   [ ] 实现 OpenAI Compatible Adapter。
-   [ ] 实现能力注册和校验。
-   [ ] 实现超时和异常处理。
-   [ ] 编写 Mock 模型测试。

**验收：** RAG 业务代码不需要知道具体使用哪个供应商。

## P4：知识库和文档管理

-   [ ] 创建 knowledge_bases。
-   [ ] 创建 documents。
-   [ ] 创建 document_versions。
-   [ ] 创建 processing_jobs。
-   [ ] 实现文件上传。
-   [ ] 实现文件类型检查。
-   [ ] 实现 SHA256。
-   [ ] 实现本地文件存储。
-   [ ] 实现文档列表和详情。
-   [ ] 实现失败重试。

**验收：** 用户能够安全上传和管理文档。

## P5：文档解析和切片

-   [ ] 实现 PDF 解析。
-   [ ] 实现 DOCX 解析。
-   [ ] 实现 TXT 解析。
-   [ ] 实现 Markdown 解析。
-   [ ] 实现文本清洗。
-   [ ] 实现递归切片。
-   [ ] 保留页码。
-   [ ] 保留文档版本。
-   [ ] 实现独立 Worker。

**验收：** 上传的文档能够正确转换为结构化 Chunk。

## P6：向量检索

-   [ ] 配置 pgvector。
-   [ ] 创建 embedding_spaces。
-   [ ] 创建 document_chunks。
-   [ ] 实现 Embedding 批量调用。
-   [ ] 实现向量写入。
-   [ ] 实现向量检索。
-   [ ] 实现全文检索。
-   [ ] 实现 RRF。
-   [ ] 实现可选 Reranker。
-   [ ] 实现租户和项目过滤。

**验收：** 能够根据自然语言问题检索到相关文档切片。

## P7：RAG 问答

-   [ ] 实现 Query Embedding。
-   [ ] 实现上下文构建。
-   [ ] 实现 Prompt 模板。
-   [ ] 实现模型生成。
-   [ ] 实现引用绑定。
-   [ ] 实现无答案拒答。
-   [ ] 实现对话记录。
-   [ ] 实现请求日志。

**验收：** 用户能够提出问题，得到基于模拟业务文档的回答和真实引用。

## P8：前端

-   [ ] 创建 Vue 3 项目。
-   [ ] 配置 TypeScript。
-   [ ] 配置 Element Plus。
-   [ ] 配置 Pinia。
-   [ ] 配置 Axios。
-   [ ] 实现登录页面。
-   [ ] 实现租户选择。
-   [ ] 实现项目选择。
-   [ ] 实现工作台。
-   [ ] 实现知识库管理。
-   [ ] 实现文档上传。
-   [ ] 实现处理状态。
-   [ ] 实现 RAG 对话页面。
-   [ ] 实现引用来源展示。

**验收：** 不需要通过 Swagger 才能完成核心业务操作。

## P9：测试和交付

-   [ ] 编写 Pytest 单元测试。
-   [ ] 编写 API 集成测试。
-   [ ] 编写 RLS 测试。
-   [ ] 编写模型 Mock 测试。
-   [ ] 建立 30--50 条 RAG 评估问题。
-   [ ] 测试 Recall@5。
-   [ ] 测试答案正确率。
-   [ ] 测试引用正确率。
-   [ ] 测试无答案拒答。
-   [ ] 测试 Prompt Injection。
-   [ ] 测试 Docker 环境。
-   [ ] 编写 README。
-   [ ] 编写部署文档。
-   [ ] 准备演示数据。

**验收：** 所有关键功能通过自动化测试，指标有实际测试记录。

------------------------------------------------------------------------

# 13. 测试与验收标准

## 13.1 RAG 测试

准备至少 30--50 个有标准答案的测试问题。

测试： - 文档解析正确性。 - Chunk 切片完整性。 - 检索 Recall@K。 -
MRR。 - 回答正确性。 - 引用准确性。 - 无答案问题的拒答能力。

拟定初始目标：

  指标             初始目标
  ---------------- ----------
  Recall@5         ≥ 0.80
  答案正确率       ≥ 80%
  引用可追溯率     100%
  无权限文档泄露   0 次

这些是拟定的验收目标，不是已取得的测试成绩。

## 13.2 OCR 测试（后续阶段）

建立模拟票据测试集，统计： - 字符识别准确率。 - 字段级准确率。 -
日期识别准确率。 - 金额识别准确率。 - 低置信度字段识别率。

## 13.3 Text2SQL 测试（后续阶段）

测试： - SQL 生成正确性。 - 查询结果正确性。 - 越权查询。 - SQL 注入。 -
危险语句拦截。 - 超时处理。

## 13.4 系统安全测试

至少覆盖： - 未登录访问。 - 越权访问其他项目。 - 跨租户文档检索。 -
文件上传攻击。 - Prompt Injection。 - SQL 注入（Text2SQL 阶段）。 -
敏感信息泄露。

## 13.5 自动化测试工具

-   Pytest
-   HTTPX
-   Vitest
-   Playwright

每个模块都需要独立测试，再进行系统集成测试。

------------------------------------------------------------------------

# 14. 开发里程碑

按照每周约三天的开发节奏，初步规划 7--8
周，实际进度以每阶段验收结果为准。

  阶段               预计周期   交付成果
  ------------------ ---------- ------------------------
  0\. 技术设计       第 1 周    设计文档、接口、数据库
  1\. 项目基础       第 2 周    前后端、数据库、认证
  2\. RAG 数据处理   第 3 周    文档解析、切片、向量化
  3\. RAG 问答       第 4 周    混合检索、引用、评估
  4\. OCR            第 5 周    票据识别和人工审核
  5\. Text2SQL       第 6 周    自然语言数据查询
  6\. Agent          第 7 周    多工具调度
  7\. 系统验收       第 8 周    测试、部署、演示

首期范围对应项目基础、权限底座和 RAG 闭环。OCR、Text2SQL、Agent
属于后续阶段，不应为了赶进度提前混入首期验收。

------------------------------------------------------------------------

# 15. 风险与应对

  风险                 应对方案
  -------------------- --------------------------------
  模型 API 不稳定      多供应商适配、超时和重试
  RAG 检索效果差       混合检索、重排序、评估集
  Embedding 维度变化   建立新索引并重新向量化
  OCR 识别错误         字段校验、人工审核
  SQL 生成危险语句     AST 检查、只读账户
  Agent 错误调用工具   权限检查、确定性路由
  开发任务过于复杂     分阶段交付、优先完成 RAG
  数据泄露             租户隔离、项目授权、审计
  Worker 重复执行      幂等键、任务锁和唯一约束
  模型能力不一致       能力注册、调用前校验和明确降级

------------------------------------------------------------------------

# 16. 首期项目目录结构

``` text
AutoMind/
│
├── frontend/
│   ├── src/
│   │   ├── api/
│   │   ├── components/
│   │   ├── views/
│   │   ├── router/
│   │   ├── stores/
│   │   └── types/
│   └── package.json
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── repositories/
│   │   ├── services/
│   │   ├── rag/
│   │   ├── ocr/
│   │   ├── text2sql/
│   │   ├── agent/
│   │   ├── llm/
│   │   └── security/
│   │
│   ├── tests/
│   └── pyproject.toml
│
├── data/
│   ├── documents/
│   ├── invoices/
│   └── sql/
│
├── docs/
│   ├── technical-design.md
│   ├── api-contract.md
│   ├── data-model.md
│   ├── development-plan.md
│   └── security-and-testing.md
│
├── scripts/
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

------------------------------------------------------------------------

# 17. 首期最终验收标准

  验收项目     标准
  ------------ --------------------------------
  系统启动     Docker 环境正常运行
  用户登录     登录、注销、令牌刷新正常
  租户管理     用户只能访问授权租户
  项目管理     项目成员权限正确
  数据隔离     跨租户和跨项目访问测试全部拦截
  文档上传     支持 PDF、DOCX、TXT、Markdown
  文档解析     能提取文本并保留来源信息
  向量化       Embedding 正常生成和存储
  混合检索     全文检索和向量检索均正常
  RAG 问答     能基于文档生成回答
  引用来源     引用可追溯到原始文档
  多模型       能切换已配置且能力兼容的模型
  异常处理     模型失败和文档处理失败可恢复
  自动化测试   关键业务和安全用例通过

------------------------------------------------------------------------

# 18. 设计冻结决策

以下决策作为 AutoMind v0.2 的设计基线：

1.  使用模块化单体架构。
2.  首期采用 PostgreSQL + pgvector。
3.  从第一阶段实施多租户和项目级授权。
4.  所有模型通过统一 Adapter 接口接入。
5.  模型 API Key 由服务端安全管理。
6.  文档使用模拟汽车业务数据。
7.  RAG 采用混合检索和可选重排序。
8.  文档处理采用 PostgreSQL 任务表 + Worker。
9.  首期不开发完整 OCR、Text2SQL 和 Agent。
10. 所有关键安全要求必须有自动化测试。
11. 模型切换必须验证能力和 Embedding 空间兼容性。
12. 所有项目数据访问必须经过服务端授权，RLS 作为纵深防护。

------------------------------------------------------------------------

# 19. 下一阶段开发入口

技术设计确认后，进入工程实施阶段。

推荐执行顺序：

1.  创建 Git 仓库和项目目录。
2.  建立 FastAPI 和 Vue 3 项目。
3.  配置 Docker Compose。
4.  建立 PostgreSQL 数据库。
5.  建立 SQLAlchemy 数据模型和 Alembic 迁移。
6.  实现登录和项目权限。
7.  编写并验证 RLS 策略。
8.  实现模型适配器和能力注册。
9.  实现文档上传与解析。
10. 实现 RAG 检索与问答。
11. 编写自动化测试和评估集。

**首期完成标准：用户登录后，在获得授权的项目中上传汽车业务文档，系统能够基于文档回答问题，并显示可追溯的答案来源；跨租户、跨项目未授权访问被可靠拦截。**

设计变更必须同步更新数据库、API、接口契约和测试文档，避免实现与设计脱节。
