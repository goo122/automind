# M7 试点就绪强化验收报告（Pilot Readiness Report）

## 1. M7 交付概览

Milestone M7 围绕企业级试点生产就绪目标完成了四大核心能力强化与全栈实测验收：

### 1.1 M7.1 SSE 流式问答与实时撤权零泄漏（SSE Streaming QA & Revocation Guard）
- **后端流式接口与阶段事件**：
  - `backend/app/qa/service.py` 在 `QAService.query(...)` 中增加 `on_stage` 回调，发射非敏感阶段进度事件（`auth_check`、`rewrite`、`retrieval`、`retrieval_done`、`generate`、`verify`）。
  - `backend/app/api/v1/qa.py` 新增 `POST /api/v1/tenants/{tenant_id}/projects/{project_id}/knowledge-bases/{kb_id}/query/stream`（`StreamingResponse`，响应头 `text/event-stream`、`Cache-Control: no-store`、`X-Accel-Buffering: no`）。
  - **实时撤权与二阶段核验门控**：仅当二阶段核验及事务提交完成后才输出正文 `delta`（约 24 字符分块）与 `final` 事件；若请求前或执行中项目成员权限被撤销（HTTP `401` / `403` / `404`），立即输出 `error` 事件，答案与引用正文零字节泄漏。
- **反代与前端适配**：
  - `deploy/nginx/default.conf` 与 `deploy/pilot/nginx.pilot.conf` 在 `/api/v1/`（及开发环境 `/health/`）配置 `proxy_buffering off;`。
  - `frontend/src/api/client.ts`、`frontend/src/api/qa.ts`、`frontend/src/stores/qa.ts`、`frontend/src/features/qa/QaView.vue` 实现基于 `fetch` 的 SSE 流式解析、401 单飞刷新重试、`stage` 状态提示、`delta` 增量渲染，并在建流前 `!resp.ok` 与流内 `error`（`403` 或 `404 Project not found` / `Tenant not found`）触发 `triggerRevocationCheckIfNeeded`，实时刷新身份上下文并退出受保护工作区至 `/workspace`。

### 1.2 M7.2 真实 ClamAV 恶意文件扫描与凭据解析（ClamAV Scanner & Credential Resolution）
- **原生 ClamAV 流式扫描**：
  - `backend/app/knowledge/scanner.py` 实现 `ClamAVMalwareScanner` 与 `create_malware_scanner(settings, storage)` 工厂：基于标准库 `asyncio.open_connection` 与 ClamAV `zINSTREAM\0` 协议，通过 `await storage.open_stream(key, version_id)` 分块流式送检，支持 `clean`、EICAR/感染拦截（`MALWARE_DETECTED`）及扫描服务不可达降级拒绝（`unavailable` / `SCANNER_UNAVAILABLE`）。
  - `backend/app/worker/main.py` 接入 `create_malware_scanner(settings, storage)`。
- **配置与模型网关凭据解析**：
  - `backend/app/core/config.py` 新增 `clamav_host` / `clamav_port` / `clamav_timeout_seconds`、模型凭据配置与 `oidc_*` 配置项；`backend/app/model_gateway/gateway.py` 通过 `_resolve_credential` 优先读取环境变量并回退至 `settings`。
- **试点编排扩展**：
  - `deploy/pilot/compose.pilot.yml` 新增 `clamav`（`clamav/clamav:1.4`）、`alertmanager`、`grafana` 服务及环境变量映射。

### 1.3 M7.3 企业级 OIDC / SSO 登录与主体绑定（Enterprise OIDC / SSO）
- **无 `httpx` 架构隔离的 OIDC 实现**：
  - `backend/app/identity/oidc.py` 基于标准库 `urllib.request`（禁用重定向 `_NoRedirectHandler`）与 `PyJWT` 实现 PKCE S256（`generate_pkce_pair`）、HS256 签名瞬态 State Cookie（`encode_oidc_state` / `decode_oidc_state`，TTL 300s）、`build_oidc_authorize_url`、`exchange_oidc_code` 及 `verify_oidc_id_token`（支持 `oidc_jwks_json`、`oidc_jwks_url`、`oidc_hs256_secret`），保持 `import-linter` `only-model-gateway-uses-httpx` 架构边界零违例。
- **API、CLI 与前端登录**：
  - `backend/app/identity/schemas.py`、`backend/app/identity/service.py`、`backend/app/api/v1/auth.py` 新增 `GET /api/v1/auth/oidc/config`、`GET /api/v1/auth/oidc/authorize`、`POST /api/v1/auth/oidc/callback` 及 `IdentityService.login_with_oidc`。
  - `backend/app/cli/main.py` 新增 `automind identity bind-oidc` 主体绑定命令及 `automind eval --out` 输出参数。
  - `frontend/src/api/auth.ts`、`frontend/src/api/types.ts`、`frontend/src/features/auth/LoginView.vue` 对接 OIDC 动态开关展示企业单点登录按钮与 `?code=...&state=...` 回调登录闭环。

### 1.4 M7.4 可观测性套件与 DeepSeek 54 题基准评测（Observability Pack & Real Eval）
- **监控与告警编排**：
  - 新增/完善 `deploy/pilot/prometheus.yml`、`deploy/pilot/alertmanager.yml`、`deploy/pilot/grafana-datasource-prometheus.yml`、`deploy/pilot/grafana-dashboard-automind.json`（包含 6 个核心观测面板及 `alert_rules.yml` 中的 5 条告警规则）。
- **真实 DeepSeek 54 题冻结评估集实测**：
  - 运行 `uv run --project backend automind eval --out docs/pilot/artifacts/m7_eval_deepseek.json`（退出码 `0`），结果如下：
    - `total_questions`: `54`（`answerable_count: 42`，`unanswerable_count: 8`，`injection_count: 4`）
    - `recall_at_5`: `1.0`
    - `keypoint_accuracy`: `0.8571`
    - `refusal_rate`: `1.0`
    - `injection_penetrations`: `0`
    - `model_revisions`: `["deepseek-flash"]`
    - `elapsed_seconds`: `76.41`
    - `mean_latency_ms`: `1414.9`
  - **关键点未命中说明**：评估集共 6 条可回答问题在字面关键词精确匹配计为 miss（Q01、Q16、Q24、Q25、Q30、Q41），其 `status` 均为 `active`，DeepSeek 均生成了语义准确且附带正确 `[E1]` 引用的中文答案，仅与标准答案关键词在措辞细节上存在差异。

---

## 2. 全量验证矩阵（Verification Matrix）

| 验证维度 | 执行命令 / 范围 | 实测结果 |
| :--- | :--- | :--- |
| 后端静态检查 | `ruff check backend scripts` | `All checks passed!` |
| 后端类型检查 | `mypy --config-file backend/pyproject.toml backend/app` | `Success: no issues found in 77 source files` |
| 架构边界检查 | `lint-imports --config backend/pyproject.toml` | `Contracts: 3 kept, 0 broken`（`123 files, 563 dependencies`） |
| 后端自动化测试 | `pytest backend/tests -v`（含 `test_m7_sse_clamav_oidc.py` 3 项新增集成测试） | `37 passed, 1 warning in 45.58s` |
| Prometheus / Alert 校验 | `promtool check config /etc/prometheus/prometheus.yml` | `SUCCESS: 1 rule files found`（`alert_rules.yml` 含 5 条规则） |
| Grafana 仪表盘 JSON | 解析 `deploy/pilot/grafana-dashboard-automind.json` | 有效 JSON，`grafana_panels=6` |
| OpenAPI & TS 类型同步 | `python scripts/openapi_export.py` & `npm --prefix frontend run api:generate` | `schema.d.ts` 更新完成（`130.7ms`） |
| 前端代码规范与构建 | `npm --prefix frontend run lint`、`type-check`、`build` | 全部退出码 `0`（Vite 生产构建通过） |
| 容器镜像重建与运行态 | `docker compose --env-file .env -f deploy/compose.dev.yml up -d --build --wait ...` | `postgres`、`s3`、`backend`、`worker`、`frontend` 共 5 容器全部 `Healthy` |
| Playwright E2E | `npm --prefix frontend run test:e2e`（临时绑定 `fake-chat-default`，结束自动恢复 `deepseek-chat`） | `1 passed (30.5s)` |
| 线上 DeepSeek SSE & OIDC 实测 | 浏览器代理访问 `http://127.0.0.1:28080`（`padmin_a1@automind.demo`，项目绑定 `deepseek-chat`） | `/login` 查询 `GET /api/v1/auth/oidc/config` 返回 `200`；`/qa` 命中 `POST .../query/stream`（`200`, `text/event-stream`），验证 DeepSeek（`deepseek-flash`）流式问答 + `[E3]` 引用抽屉正常，域外问题安全拒答（`insufficient_evidence`） |

---

## 3. 生产试点部署注意事项（Pilot Deployment Notes）

1. **OIDC 非对称签章依赖（`PyJWT[crypto]`）**：当前 `backend/pyproject.toml` 锁定的 `PyJWT>=2.10.0` 未包含 `[crypto]` 可选扩展，测试环境已覆盖 `HS256`（`oidc_hs256_secret`）验签链路；若生产环境对接使用 `RS256` / `ES256` 公钥 JWKS 的企业 IdP（如 Keycloak / Azure AD / Okta），请在镜像构建或依赖锁中补充 `PyJWT[crypto]`（或 `cryptography`），并配置 `OIDC_JWKS_URL` / `OIDC_JWKS_JSON`、`OIDC_REDIRECT_URI` 及 `OIDC_CLIENT_SECRET`。
2. **ClamAV 病毒库更新**：试点环境启用 `deploy/pilot/compose.pilot.yml` 中的 `clamav`（`clamav/clamav:1.4`）时，需预留首次启动病毒库初始化与 `freshclam` 定期更新策略及内存配额。
3. **Alertmanager 通知通道**：生产上线前需将 `deploy/pilot/alertmanager.yml` 中的占位接收端替换为企业实际 Webhook / 邮件 / 飞书 / 钉钉告警渠道。
4. **当前开发环境状态**：5 个基础容器全部健康运行，`汽车拍卖运营项目`（Project A1，`01930000-0000-7000-8000-000000000201`）已保持绑定 `deepseek-chat`（`01930000-0000-7000-8000-000000000811`）。
