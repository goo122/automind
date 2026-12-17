# AutoMind 企业级汽车业务智能助手

后续开发请先查阅 [AutoMind 后续开发计划 V2.0](docs/AutoMind_后续开发计划_V2.0.md)，按其中的当前进度、任务清单与验收标准继续。

AutoMind 是一个面向汽车经销、二手车拍卖、车况评估与售后质保场景的企业级知识库与业务智能平台。系统基于 **FastAPI + PostgreSQL 16（pgvector + 全表 FORCE RLS）+ S3/RustFS 版本桶 + 异步 Worker + Vue 3 / Vite / Element Plus** 构建，现已完成 **M0–M8 全阶段业务能力** 及 **Batch 1 安全边界加固 + Batch 2 体验/性能/架构优化**。

---

## 1. 核心能力与架构模块

| 模块 | 核心能力说明 | 关键后端代码 | 关键前端视图 |
| :--- | :--- | :--- | :--- |
| **M1 多租户与实时鉴权** | 平台管理员/租户/项目三层隔离；本地密码与企业 OIDC 登录；Refresh Token 家族轮换与 CSRF 防护；成员撤权毫秒级失效 | [access](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/access/service.py) | [MembersView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/governance/MembersView.vue) |
| **M2/M4 文档入库与版本生命周期** | 支持 PDF / DOCX / Markdown / TXT 上传（S3 Object Versioning）、独立子进程解析、死信重试、文档撤回与全链路 S3 物理清除 | [knowledge](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/knowledge/service.py), [processor](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/ingestion/processor.py) | [KnowledgeView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/knowledge/KnowledgeView.vue) |
| **M3/M6 统一模型网关与混合检索** | `deepseek-chat`、阿里云百炼 `qwen-text-embedding-v3`（1024 维 HNSW）、`qwen-vl-ocr` 与离线 `FakeProvider` 统一经模型网关出站策略、数据分级、预算扣减与费用台账；支持严格合规 / 智能混合两种问答模式与 SSE 三阶段耗时统计 | [gateway](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/model_gateway/gateway.py), [qa](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/api/v1/qa.py) | [QaView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/qa/QaView.vue), [AiSettingsView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/governance/AiSettingsView.vue) |
| **M5/M7 容灾演练与扫描防线** | Stage 1 DR 账本导出、尾部缺口识别、项目自动冻结与人工解冻；ClamAV 恶意文件扫描路由 | [dr](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/dr/service.py), [scanner](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/knowledge/scanner.py) | [AuditView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/audit/AuditView.vue) |
| **M8.1 视觉 OCR 与人工复核** | 扫描件 PDF 经统一网关调用 `qwen-vl-ocr` 识别；存在漏页（`processed_pages < page_count`）、空白占位符或低于阈值时禁止自动发布并进入人工校对队列 | [ocr](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/ingestion/ocr.py), [ocr_review](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/knowledge/ocr_review.py) | [KnowledgeView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/knowledge/KnowledgeView.vue) |
| **M8.2 经营问数（Text2SQL）** | 基于 `sqlglot` AST 遍历严格审计只读 SQL、强制最外层 `LIMIT`、阻断危险系统函数（如 `set_config`）与非白名单表；独立最低权限只读角色 `automind_analytics_ro` 执行 | [sql_guard](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/analytics/sql_guard.py), [analytics](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/analytics/service.py) | [AnalyticsView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/analytics/AnalyticsView.vue) |
| **M8.3 受控企业智能体与审批** | 3 只读 + 2 写操作工具；细粒度申请/审批权限分离、禁止自批、`Idempotency-Key` 幂等、24h 有效期、执行前车辆状态/保留价漂移复核；队列与详情弹窗展示原值/新值/调价比例/预估费用/申请人与风险提示 | [agent](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/agent/service.py) | [AgentView.vue](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/frontend/src/features/agent/AgentView.vue) |

---

## 2. 环境准备与快速启动

### 2.1 依赖环境
- Python 3.12+ 与 [`uv`](https://docs.astral.sh/uv/)
- Node.js 24+ 与 `npm`
- Docker Desktop / Docker Engine（含 Compose v2）

### 2.2 环境变量配置（`.env`）
复制样例配置并根据需要填写模型密钥与宿主机端口：

```powershell
Copy-Item .env.example .env
```

关键变量说明（参见 [.env.example](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/.env.example) 与 [compose.dev.yml](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/deploy/compose.dev.yml)）：
- **角色分离数据库连接串**：`MIGRATOR_DATABASE_URL`、`DATABASE_URL`（`automind_api`）、`WORKER_DATABASE_URL`（`automind_worker`）、`ANALYTICS_DATABASE_URL`（`automind_analytics_ro`）。
- **外部公网模型域名白名单**：`ALLOWED_PUBLIC_MODEL_DOMAINS=api.deepseek.com,dashscope.aliyuncs.com,api.openai.com`（仅允许白名单精确域名与 HTTPS 443 端口，且拒绝解析至私网/回环/链路本地 IP）。
- **真实模型凭证与 OCR**：
  - `DEEPSEEK_API_KEY`：用于 `deepseek-chat` 对话、Text2SQL 与智能体工具规划。
  - `QWEN_API_KEY`：用于阿里云百炼 `qwen-text-embedding-v3`（1024 维向量）与 `qwen-vl-ocr`（视觉 OCR）。
  - `OCR_ENABLED=true`、`OCR_PROVIDER=qwen_vl`、`OCR_MODEL_NAME=qwen-vl-ocr`、`OCR_MIN_CONFIDENCE=0.85`。
- **生产 / 预发安全门槛**：`APP_ENV=production` 或 `staging` 时强制校验高熵 `JWT_SECRET_KEY`（不少于 32 字符且拒绝已知开发占位符），并禁止启用 `MALWARE_SCANNER=noop`。

### 2.3 一键启动容器、数据库迁移与演示数据

```powershell
# 1. 构建并启动 postgres / s3 / backend / worker / frontend（必须显式指定 --env-file .env）
docker compose --env-file .env -f deploy/compose.dev.yml up -d --build --wait postgres s3 backend worker frontend

# 2. 执行 Alembic 迁移至最新版本（当前头版本 0024_enterprise）
uv run --project backend alembic -c backend/alembic.ini upgrade head

# 3. 灌入 M1-M8 全量汽车业务演示数据（用户、租户、知识库、车辆库存、拍卖成交与质保理赔）
uv run --project backend automind seed --stage m3
uv run --project backend automind seed --stage m8

# 4. 探测真实模型连通性（可选，需已填对应 API Key）
uv run --project backend automind model probe --profile deepseek-chat
uv run --project backend automind model probe --profile qwen-vl-ocr
```

演示模型预算按 UTC 日期记账。如果开发环境跨日后提示 `QUOTA_EXCEEDED`，可运行
`uv run --project backend automind model prepare-demo` 补齐内置租户当日缺少的预算和模型授权。
已有额度、用量和授权设置会被保留。

首期「库存处置」可从工作台或左侧菜单进入。业务线管理员核对实际库存快照和成交覆盖日期后，通过
「登记数据批次」确认来源。分析员查看车辆证据并填写调价申请，另一名有审批权限的人员在「业务办理」中处理。
在批次时效或覆盖范围待确认时，页面可查询车辆和拍卖明细，调价草稿入口将在批次确认后开放。

拥有工单申请权限的人员可以通过「售后接待」按 VIN 查看项目内工单、理赔记录及本人申请，填写问题并提交审批。

同一权限下，打开「质保理赔」可按理赔单号、VIN、车型、状态、金额区间和报案日期查找案件。点击「看详情」核对车况、里程、电池 SOH、同车其他理赔及售后工单。工单未提供维修结论。点击统计条可下钻到对应状态的案件。待补件、待复核计入受理中。

在详情中填写适用地区，核对业务日期（默认报案日），点击「匹配政策」。还需具备知识库读取权限。展开结果可查版本、有效期、原文和片段 ID。用演示案件 `CLM-2026-A001` 输入「上海」可查看待核实的售后规范。匹配本身不会更改案件。提交审核时会保存选定的单条主要依据及其地区、日期和材料核对结果。

政策入库时将分类设为 `质保政策` 或 `warranty`，也可添加 `warranty` 标签。按审批后的适用范围填写独立标签，例如 `车型:AM-E9 2025款 四驱性能版`、`地区:上海`，使用英文冒号，同类可多选。仅在政策明确通用时使用 `车型:全车型` 或 `地区:全国`。车型按案件完整名称比较，地区按输入全称比较。缺少范围标签或生效日期的结果需要人工核实。

**材料核验**　在适用条款中单独写一行 `必需材料：电子保单、保养记录`，用顿号分隔必须同时提供的材料。系统也识别演示规范中“车主凭电子保单与保养记录”的定损维修条款。展开条款并人工确认适用后，逐项选择「已核验」或「确认缺件」。无法查证时保留「待核验」。核验仅针对该片段，条件性要求、替代材料和未识别的条款请人工核查。未接入附件系统，撤销确认、关闭详情或重新匹配会清空核验结果。

**案件核对**　点击疑似重复单号查看原案。金额对比按同类已核准、已结案案件计算，少于 5 件不做高低判断。「生成 AI 核对建议」通过项目模型网关选择优先检查项，失败时显示规则清单。建议不触发审核或付款。

**人工审核**　业务线管理员可对受理中案件退回补件、通过或驳回。通过和驳回须选定主要依据，确认其适用并填写意见。通过还须核验所选条款列出的全部材料。待补件时，具备工单申请和知识库读取权限的人员填写补交说明后提交复核。复核须重新核对依据。提交后可在审核记录中查看流转、材料和引用原文。原文按当前访问权限和历史版本保留期限读取。

**本机验收**　在已迁移且导入演示数据的开发环境运行 `uv run --project backend python scripts/claim_review_smoke.py`。需安装前端依赖和 Playwright Chromium，前端地址为 `http://127.0.0.1:28080`。脚本会创建独立临时案件并在结束时清理该案及其记录。
相同车辆、问题分类和描述的在办工单或待审批申请会阻止重复提交。审批通过后可以在接待页看到工单编号和办理状态。

「经营分析」中的「成交周报」默认比较北京时间最近两个完整的周一至周日。
成交率为成交数除以成交、流拍及取消的合计数。可按城市或品牌车型查看明细。
仅在已确认的成交数据覆盖两个完整自然周，且两周都有记录时提供变化和各分组的影响值。

第五期「交割台账」位于 `/delivery`，向运营员和业务线管理员开放。按成交单登记，首次保存人成为责任人。
按本项目交割手册确认截止日和材料清单，录入累计实收及收款凭证编号。已保存的材料名称需保留，
逐项核验后填写档案编号。实收与成交价一致、清单全部核验后，确认实际交割完成即可锁定记录。
台账按北京时间显示今日到期及逾期提醒。历史交割天数仅供参考，未登记的成交单显示待核实。
付款与材料状态由经办人核实录入，附件原件存放在对应档案系统。

[岗位协作与业务提效实施方案](docs/AutoMind_岗位协作与业务提效实施方案.md)

### 2.4 访问入口与内置演示账号
- 前端地址：`http://127.0.0.1:${FRONTEND_HOST_PORT:-8080}`
- 后端 API 与探针：`http://127.0.0.1:${BACKEND_HOST_PORT:-8000}/health/ready`
- 演示密码（全部内置演示账号通用）：`DemoPass!2026`
- 常用角色账号（定义于 [seed_fixtures.py](file:///d:/agent/%E4%BC%81%E4%B8%9A%E7%BA%A7%E6%B1%BD%E8%BD%A6%E4%B8%9A%E5%8A%A1%E6%99%BA%E8%83%BD%E5%8A%A9%E6%89%8B/backend/app/cli/seed_fixtures.py)）：
  - `padmin_a1@automind.demo`（租户 A / 项目 A1 项目管理员，可审批、管理知识库、切换模型）
  - `analyst_a1_1@automind.demo`（租户 A / 项目 A1 分析员，可问答、问数、发起智能体工单/调价申请）
  - `operator_a1@automind.demo`（租户 A / 项目 A1 运营人员，仅可申请售后工单，无权发起调价或自批）
  - `padmin_b1@automind.demo`（租户 B / 项目 B1 项目管理员，用于验证跨租户隔离）

---

### 2.5 制度更新

业务线管理员和资料管理员可打开[制度更新](http://127.0.0.1:28080/policies)，选择文档后点击「对比与修订」。

1. 在「历史对比」选择一个仍可访问的旧版，与当前发布版逐行核对。旧版受原有历史保留期和撤回状态限制。
2. 在「修订草稿」修改 Markdown 或 TXT 正文、分类、标签和北京时间有效期。金额、期限、材料与范围从正文提取，校正原文后重新预览。案件筛选使用结构化标签，修改正文适用范围时请同步核对 `地区:上海`、`车型:全车型` 等标签。
3. 查看变更摘要、条款差异、潜在冲突和在办案件。质保使用 `warranty` 分类或标签，交割使用 `delivery` 分类或标签。缺少地区或车型标注时请人工核实，系统不更改案件。
4. 核实后勾选确认并提交。草稿只在当前页面保留。此入口仅提交当前有效的修订，未设置定时发布。处理成功后才替换当前版本，若提示入库中，请到「知识库管理」查看任务。PDF、DOCX 仅对比索引提取文本，更新原文件仍需走知识库上传。单版上限 6 万字符、2000 行。
5. 「更新待办」列出已失效、30 天内失效的文档及待补充的知识主题。项目按知识库记录迁移上线后的无答案主题计数，不回填他人历史问答。补齐并复测后点击「已补充并复测」。同一主题再次出现会重新进入待办。「我的无答案问题」仅显示当前用户的历史提问。

本地演示环境可在 `frontend` 下执行 `npm run test:e2e -- -g "制度更新人工发布"`。用例会创建独立演示文档，完成后撤下该文档。

### 2.6 库存分析助手

从「库存处置」点击「开始任务」，或从「业务办理 → 发起业务」选用长库龄示例。试点账号需有库存处置读取权限，分析和办理还需知识库读取权限。

1. 输入“查询库存满30天的车辆”可查看清单。默认库龄至少 30 天，“超过30天”从 31 天开始。一次最多显示 50 辆，可补充 VIN、成交单号或“地区:上海”缩小范围。
2. 输入“找出库存超过 30 天、电池健康度低于 85% 的新能源车辆，结合历史成交给出处理建议”。多辆匹配时选择一辆，查看近 90 天流拍记录、可比成交和有效制度原文。SOH 等于 85% 或缺失的车辆不会进入这次筛选。
3. 核对批次和制度，按需勾选引用片段。具备申请权限且数据符合条件时，可带入调价表单，核对目标金额、理由和车辆，再手动提交审批。草稿不会自动修改保留价。
4. 同一标签页刷新后可继续任务。任务从创建起 15 分钟有效，超时或证据变化后请重新查询。步骤失败可单独重试。审批记录独立保存，无需因任务过期重复提交。

详见[第八期实施与验收记录](docs/AutoMind_后续开发计划_V2.0.md)。

### 2.7 售后会话与任务恢复

在「售后接待」按以下顺序试用。演示车辆属于星辰汽车集团的汽车拍卖运营项目。

1. 输入“查历史理赔”，根据提示补充 `LSVAM2026E9000102`。也可直接输入“查成交单号 DEAL-2026-A006 的历史理赔”或提供工单编号。出现多个标识时先选定一个。
2. 追问“它最近维修费用是多少”。系统按工单创建时间取最新一条，展示工单号和预估费用。暂无实付结算数据，理赔金额不计作维修费用。
3. 输入“给这辆车申请电池检查”。核对车辆、已有同类申请及分类，填写故障现象、发生场景、检查说明和预估费用，手动提交审批。恢复会话不会提交申请。
4. 「查看和设置偏好」可指定默认历史页签及紧凑表格。偏好仅在当前浏览器按账号、租户和项目保存，可单独清除。

同一标签页在 15 分钟内可恢复最近的车辆、单号、补问或办理步骤。刷新会重新校验权限及单据归属。故障描述、手填金额和其他未提交的表单内容不会持久保存，刷新后需要重新填写。切换业务线、退出或点击「清除会话」可清除当前售后上下文。库存任务恢复时若制度依据变化，需要重新筛选。

### 2.8 主动预警与统一待办

从顶部「待办」或侧栏「待办中心」进入。顶部数字表示当前账号、当前业务线尚未知悉的可办理事项。侧栏「业务办理」仍显示原审批队列数量。

1. 在「我的待办」输入 VIN、单号、事项或责任人筛选。点击「高风险」「即将到期」「已逾期」查看相应范围。本人发起的审批在「我发起的申请」中查看。
2. 同一车辆的库存和车况风险合并为一条。点击行首箭头查看个人记录。「已知悉」仅确认本次提醒，风险、责任人或期限发生变化时可再次提醒。
3. 点击「查看原单」进入业务页面处理。返回待办后可手动刷新。交割完成、补件重提、工单关闭等状态会在下一次扫描同步。待核实事项不直接算作逾期。
4. 扫描在页面打开、页面重新可见、路由切换及页面可见期间每分钟触发。关闭网页后不执行后台扫描。当前仅提供站内提醒。

试点阈值、权限、证据和回退方式见[第十期记录](docs/AutoMind_后续开发计划_V2.0.md)。

### 2.9 经营驾驶舱

点击侧栏「经营驾驶舱」或在「经营分析」进入。默认显示最近 30 天，日期包含起止日，最长 366 天。可切换经营总览、库存与新能源、区域排行、售后与交割、AI 使用。可见看板取决于当前授权。

1. 在「经营总览」选择城市、品牌、车型。点击指标、趋势柱或排行查看明细。顶部导出本看板主数据，明细抽屉可导出所选分组的全部行。切换项目会清除筛选和旧明细。
2. 拍卖成交率分母含流拍和取消。比较指标可选成交金额、成交量或成交率，成交率变化使用百分点。环比取前一等长周期，同比取去年对应日期。数据覆盖未经确认时仅展示已录入记录。
3. 当前库存包含在库和在拍车辆，库存价值按保留价估算。日期仅影响期间成交，无法回溯历史库存。周转参考用期间成交量除以当前库存，缺少日均库存时不能作为正式周转率。
4. 售后按工单创建日期、理赔按报案日期、交割按成交日期筛选。历史工单无关闭时间时不纳入平均结单时长。逾期率仅统计有登记的交割单。单击指标可核查分母范围。
5. AI 用量按 UTC 记账日期筛选。项目管理员可见项目调用量和已结算消耗，租户日预算仅对具有租户审计权限的用户可见。AI 数据不受车辆条件影响。

当前试点按单项数据源最多 10,000 行读取，超过限制会提示缩短周期或使用专项台账，不截断统计。

### 2.10 经营决策

从经营驾驶舱进入[经营决策](http://127.0.0.1:28080/insights)。选择指标后，按城市、品牌或车型查看贡献，点击「查看单据」核对两期 VIN、批次或业务单号。

- 北京时间截至昨日，每期 30 天，共四期。成交率为成交单占全部拍卖结果的比例，含取消单。按各组成交量占同期全部拍卖结果的比例之差计算贡献，舍入尾差分配给绝对贡献最大组。理赔按报案日汇总已登记申请额，含拒赔。每期至少 5 单，拍卖还需确认覆盖。任一来源在分析窗口超过一万单时提示使用专项台账。
- 库存取期末确认的在库及在拍车辆。确认批次时保存当批车辆，旧快照缺少明细时只看总量。缺期末记录时不以当前库存回填。成交率变化达到 5 个百分点，或库存、理赔申请额相对变化达到 20% 时提示复核。上期为零时不算相对变化。
- 展开风险行查看库龄、流拍、价格、车况得分，缺项时总分仅为下限。近 90 天同城、品牌、车型、能源类型且排除本车的有效成交至少 5 笔并确认覆盖后，显示最低价、中位价和最高价。结合车况人工复核，不自动调价。
- 每人每天每项指标可记录一次采纳选择和理由。采纳次日起观察 30 个完整自然日，按页面日期手动复盘。数据不足时不推算效果。前后变化不能证明因果关系，阈值和观察期均为试点假设。

### 2.11 智能经营报告

1. 业务线管理员进入[经营报告](http://127.0.0.1:28080/reports)，选择类型和截止日，点击「生成草稿」。日报取单日，周报取周一至周日，月报取自然月。售后、质保、交割和 AI 成本专题取最近 30 天，比较前一个等长周期。库存、新能源专题使用生成时的库存快照，无历史环比。
2. 概览、指标、业务分析、风险、建议和来源由驾驶舱数据按规则生成。拍卖覆盖未确认时请先核对批次。工单和交割状态取生成时，理赔按申请额，AI 费用按 UTC 预算日统计。上游补录后重新生成会新增版本，历史内容不随源数据更新。
3. 管理员可下载 Markdown、Excel 或 PDF 核对草稿。确认「审核通过」后才能单独确认「分发此版本」。同一管理员可以审核和分发。分析员只能查看和下载业务线内已分发的普通报告，交割与 AI 成本专题仅管理员可见。系统不向站外发送文件。
4. 每类报告单独开启定时生成，默认关闭。按北京时间，日报及专题次日起每天生成，周报下周一起每周生成，月报下月首日起每月生成。后端每分钟检查到期任务，跳过冻结项目和管理员资格失效的任务。失败保留到期日，下一轮重试。停机后逐期补跑，同一任务周期只生成一个版本。关闭开关停止后续生成，历史记录保留。

### 2.12 企业接入

在管理菜单打开[企业接入](http://127.0.0.1:28080/enterprise)。业务线管理员可提交同一来源的 V1 增量批次，查看下一序号、业务表差异和源端核对摘要。CRM 回写只有在收到匹配的源端记录后才标记为已确认。已映射成员可按本人实时权限拉取待办、审批和报告索引。

当前使用模拟源。建议先运行[隔离验收测试](backend/tests/integration/test_enterprise.py)。手动导入会更新所选业务线的数据，车辆或拍卖变动后需要重新确认数据覆盖。字段、重试和回退流程见 [F14 接入说明](docs/pilot/F14_企业接入与模拟验收.md)及[模拟批次](docs/pilot/F14_mock.json)。

### 2.13 F15 隔离验收

本机模拟回归结果、压测数据和待解决问题见 [F15 全量验收报告](docs/pilot/F15_全量验收报告.md)。复跑前阅读[复验与发布手册](docs/pilot/F15_复验与发布手册.md)，使用独立环境。当前尚未获准生产发布。

### 2.14 智能协同

进入「业务办理 → 智能协同」，输入单车目标，例如「LSVAM2026E9000102 查理赔记录，若 SOH 低于 85%，申请电池检测工单，预算 1200 元」。系统自动查询车况，并据此执行相关查询和条件判断。核对草稿后点击「确认并提交审批」，可在「申请记录」跟踪结果。具体限制与示例见[智能协同验收记录](docs/pilot/F15_智能协同验收.md)。

### 2.15 统一汽车业务助手

在「日常协同 → 汽车业务助手」输入「检查本月经营情况，分析积压车辆，制定处置方案并准备经营周报」。选择库存车辆后可继续核对成交和定价依据。要联查理赔，可输入「分析库存满30天的车辆，选车后查车况和理赔记录」。详见[任务规划、验收与限制](docs/pilot/统一汽车业务助手.md)。

助手支持在同一标签页内连续追问。例如先输入「查理赔记录」，再补充 VIN，随后输入「再查交割」。任务记忆更新后保留 15 分钟，可手动清除。

遇到临时故障，助手会核对库存任务进度、保留可用的单车查询结果，并在模型超时时为明确的查询切换到只读工具。缺少审批依据时暂停办理。详见[失败处理与验收](docs/pilot/统一汽车业务助手.md#任务失败后如何继续)。

## 3. 安全边界与体验约定

1. **数据库强制行级隔离（FORCE RLS）与最小权限角色**：
   - 所有租户/项目业务表启用 `ENABLE + FORCE ROW LEVEL SECURITY`。
   - Text2SQL 仅通过只读角色 `automind_analytics_ro` 执行，禁止读写无关业务表与系统视图，并在 `sql_guard.py` 中基于 `sqlglot` AST 拦截 `set_config`、`current_setting`、`pg_*`、逗号隐式连接及子查询越界，同时强制最外层 `LIMIT`。
2. **SSE 流式问答安全边界与三阶段计时**：
   - 为避免在权限核验或引用溯源完成前将未核验文本推流到客户端，`/api/v1/.../query/stream` 在生成过程中先实时推送阶段事件（`stage`：检索、核验、生成），待答案生成、引用完整性与实时上下文鉴权（防止会话中撤权泄露）全部通过后，再按 24 字符分块推送 `delta` 与最终 `final` 载荷。
   - 每个完成流都会采集并下发 `stream_metrics`（同时记录零明文结构化日志 `qa_stream_completed`）：
     - `first_stage_ms`：首个阶段进度事件耗时；
     - `first_content_ms`：完成核验后首个正文 `delta` 输出耗时；
     - `total_ms`：流式问答完整结束耗时。
3. **高风险写操作审批门控**：
   - 申请与审批权限拆分；严格禁止 `approver == requester` 自批（返回 `403 SELF_APPROVAL_FORBIDDEN`）；强制携带 `Idempotency-Key`、24 小时过期校验与执行前业务状态/保留价漂移校验（`409 BUSINESS_STATE_CHANGED`）。

---

## 4. 测试、静态检查与评测命令

### 4.1 后端检查与离线单元测试

```powershell
uv run --project backend ruff check --config backend/pyproject.toml backend scripts
uv run --project backend mypy --config-file backend/pyproject.toml backend/app
uv run --project backend lint-imports --config backend/pyproject.toml
uv run --project backend pytest backend/tests/unit -v
```

### 4.2 集成测试、Text2SQL 评测与 OpenAPI 同步

```powershell
# 需 Postgres + S3 运行（集成测试会验证真实 FORCE RLS、OCR、Text2SQL 与 SSE）
uv run --project backend pytest backend/tests/integration -v
uv run --project backend automind eval-text2sql
uv run --project backend python scripts/openapi_export.py
```

### 4.3 前端校验、按需构建与 Playwright E2E

```powershell
npm --prefix frontend run api:generate
npm --prefix frontend run lint
npm --prefix frontend run type-check
npm --prefix frontend run build
npm --prefix frontend run test:e2e
```

---

## 5. 已知限制与注意事项

1. **Docker 后端热变更与 Nginx 缓存**：重建或重启 `backend` 容器后，建议执行 `docker compose --env-file .env -f deploy/compose.dev.yml restart frontend` 刷新 Nginx 上游解析缓存，避免出现短暂 `502 Bad Gateway`。
2. **视觉 OCR 页数与大文件边界**：单份扫描 PDF 默认通过 `vision_ocr` 最多连续识别 `20` 页；若总页数超过已处理页数或文本仅含图片占位符且可识别正文不足，系统将显式降级置信度并禁止自动发布，需管理员在 OCR 复核队列人工校对后发布。
3. **本地开发代理假 IP 说明**：当 `APP_ENV=development` 时，外发策略允许受信任白名单域名在本地代理场景下解析至 `198.18.0.0/15`；进入 `staging` / `production` 后该开关强制关闭，严格拒绝一切非公网可路由 IP。
4. **首字正文体感时延**：受「先核验引用与实时权限、后分块输出正文」安全边界约束，`first_content_ms` 近似等于服务端完整生成与核验耗时；用户等待期间通过 `stage` 阶段事件获得实时进度反馈。
