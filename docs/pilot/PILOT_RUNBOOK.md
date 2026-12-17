# AutoMind 试点部署、告警响应、升级回退与 Stage 1 灾备运维手册 (Runbook)

**适用基线**：AutoMind v1.0 试点版（Stage 1）  
**配置清单**：[compose.pilot.yml](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/compose.pilot.yml) · [nginx.pilot.conf](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/nginx.pilot.conf) · [postgres-wal.conf](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/postgres-wal.conf) · [prometheus.yml](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/prometheus.yml) · [alert_rules.yml](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/alert_rules.yml)

---

## 1. 试点生产拓扑与职责边界

1. **接入网关（`frontend`）**：同源 HTTPS（TLS 1.2/1.3），单文件上传上限 `25m`（覆盖 20 MiB 契约），`/api/v1/` 与 `/health/` 强制附加 `Cache-Control: no-store`，外部访问 `/metrics` 返回 `403`。
2. **无状态应用副本（`backend-1`、`backend-2`）**：基于 `automind_api`（`NOSUPERUSER / NOBYPASSRLS`）运行，双阶段数据库核验授权、短事务预留硬预算与共享租约并发槽位。
3. **异步导入与物理清理（`worker-1`、`worker-2`）**：基于 `automind_worker` 运行，子进程隔离解析、安全扫描、跨代次重建与 S3 `storage_version_id` 物理擦除。
4. **数据库（PostgreSQL 16 + pgvector）**：启用 `wal_level = replica` 与 `archive_mode = on` 连续归档至独立卷 `pilot_pg_wal_archive`，支撑 PITR 时间点恢复。
5. **对象存储（启用 Bucket Versioning）**：存储负责人登记为 `infra-storage-oncall`（通过容器标签 `automind.storage.owner` 显式追踪），严禁关闭多版本保留。
6. **受控出站策略（`egress-allowlist.conf`）**：禁用 HTTP `3xx` 重定向，内网端点仅放行白名单 `host:port`。
7. **独立安全变更台账（`security_change_ledger` + 外部故障域副本）**：所有 `member_revoked`、`user_disabled`、`doc_withdrawn` 操作同步写入单调递增序号 `seq_no`；若环境配置 `DR_LEDGER_PATH`，同步追加写入独立故障域卷 `pilot_dr_ledger`。

---

## 2. Prometheus 告警响应矩阵（无高基数租户标签）

| 告警名称 | 触发条件 | 级别 / 值班责任人 | 标准处置流程 |
|---|---|---|---|
| `AutoMindApiHighFailureRate` | 5 分钟 5xx 失败率 `> 5%` 且总请求 `>= 20` | Critical / `app-oncall` | 1. 按响应 `X-Request-ID` 检索应用日志；<br>2. 检查 `/health/ready` 与上游模型连通性；<br>3. 若新镜像发布引发，立即执行回退。 |
| `AutoMindQaP95LatencyHigh` | 问答端到端 P95 `> 12s` 持续 2m | Warning / `backend-lead` | 1. 拆解 `automind_qa_stage_duration_seconds`（`rewrite` / `retrieval` / `generate`）；<br>2. 若 `generate` 慢则切换/降级模型档案，若 `retrieval` 慢则检查 `EXPLAIN (ANALYZE, BUFFERS)` HNSW 计划。 |
| `AutoMindListP95LatencyHigh` | 列表接口 P95 `> 500ms` 持续 2m | Warning / `backend-lead` | 1. 检查 PG 活跃连接与锁等待；<br>2. 确认未出现误删索引或高膨胀表。 |
| `AutoMindIngestionQueueBacklog` | `automind_ingestion_oldest_queued_seconds > 600` 持续 5m | Warning / `worker-oncall` | 1. 检查 `worker-1/2` 存活与解析子进程内存；<br>2. 查看 `document_processing_jobs.error_code` 是否存在批量模型限流或 S3 超时；<br>3. 按需扩容 worker 副本。 |
| `AutoMindSecurityOrOutboundBlock` | `cross_scope_denied` / `outbound_blocked` / `project_frozen` 5m 内 `> 0` | Page / `security-platform-lead` | 1. 调阅只读脱敏 `audit_events` 与 `request_id`；<br>2. 若为未授权端点重定向或 SSRF 企图，立刻停用相关模型档案；<br>3. 若为灾备尾部缺口冻结（`PROJECT_FROZEN`），按第 4 节人工核对后解冻。 |

---

## 3. 零停机迁移与发布回退（Expand → Backfill → Switch → Observe → Contract）

1. **禁止直接破坏性变更**：严禁在一个版本窗口内删除旧列、收窄约束或改名在用表字段；`CREATE INDEX CONCURRENTLY` 必须置于独立非事务 Alembic 迁移并断言 `pg_index.indisvalid = true`。
2. **标准发布顺序**：
   - **Expand**：仅由单实例持迁移锁执行 `alembic upgrade head`（新增列/表/函数必须兼容上一版应用读写）；
   - **Switch & Observe**：滚动重启 `backend-1/2` 与 `worker-1/2`，观测 `/health/ready`、`/metrics` 与核心功能至少一个观察窗；
   - **异常回退**：若观察窗出现异常，**直接将应用与 Worker 镜像回退至上一稳定版本**；因数据库处于 Expand 兼容态，回退期间无需停机或立刻回滚表结构；
   - **Contract**：仅在确认观察窗完全稳定、不再需要回退后，安排下一窗口清理已废弃列。

---

## 4. Stage 1 灾难恢复与独立台账对账标准流程（目标 RPO ≤ 15m · RTO ≤ 4h）

**台账保管登记模板**：
- 台账保管人（Custodian）：`ops-sec-custodian-primary`
- 最近签收确认序号：`last_acked_seq`（记录于 `.manifest.json`）
- 尾部缺口冻结策略：**一旦发现 `max_visible_seq < expected_last_seq` 或序号不连续，自动置全部活跃项目为 `frozen = true`，API 拒绝服务并返回 `503 PROJECT_FROZEN`**。

### 四步标准恢复流程
1. **故障定界与停流**：停止前端写入口及全部 `worker` 副本，锁定 PG 基础备份与最近归档 WAL 时间点 `T0`，以及 S3 版本库现状。
2. **数据库恢复与 S3 完整性核验**：恢复 PostgreSQL 至目标时间点后，执行：
   ```bash
   uv run --project backend automind dr verify-s3
   ```
   确认全部 `published_version` 对应的 `(storage_key, storage_version_id)` 及 SHA-256 100% 一致可读。
3. **强制清空会话、重放可见台账与尾部缺口检测**：
   ```bash
   uv run --project backend automind dr reconcile --ledger <ledger.jsonl> --expected-last-seq <last_acked_seq> --custodian <custodian>
   ```
   - 该步骤强制清空全量 `auth_sessions` 要求全员重登、重置残留 `running` 租约，并重放已知的撤权/禁用/文档撤下事件。
   - **若输出 `status = "frozen_tail_gap"`**：表示独立台账存在尾部缺口，受影响项目保持 `503 PROJECT_FROZEN` 冻结状态，**严禁直接放行！**
4. **人工核对重建与解冻**：
   - 运维持 `expected_last_seq` 与缺失区间向企业身份源负责人（IdP/HR）及业务资料管理员逐一核实缺失期间的成员撤权、账号停用与文档撤下清单，并在恢复库中手工补全操作；
   - 核对签收无误后，逐项目执行解冻：
     ```bash
     uv run --project backend automind dr unfreeze --tenant-id <tid> --project-id <pid> --operator <ops-oncall> --note "<核对单号>"
     ```
   - 通知用户重新登录，并对已被撤权账号及已撤下手册执行冒烟核验，归档真实 RPO/RTO 演练记录。
