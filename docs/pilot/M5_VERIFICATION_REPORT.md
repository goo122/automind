# AutoMind 试点验收与 M5 实测验证报告

**验证日期**：2026-12-06  
**验证环境**：Windows 11 + Docker Compose (`postgres pg16 + pgvector`、`rustfs/rustfs:1.0.7`、`automind-backend`、`automind-worker`、`automind-frontend`)  
**原始证据文件**：
- [m5_load_round1.json](file:///d:/agent/企业级汽车业务智能助手/docs/pilot/artifacts/m5_load_round1.json)
- [m5_load_round2.json](file:///d:/agent/企业级汽车业务智能助手/docs/pilot/artifacts/m5_load_round2.json)
- [m5_upgrade_rollback_report.json](file:///d:/agent/企业级汽车业务智能助手/docs/pilot/artifacts/m5_upgrade_rollback_report.json)
- [m5_dr_drill_report.json](file:///d:/agent/企业级汽车业务智能助手/docs/pilot/artifacts/m5_dr_drill_report.json)

---

## 1. 试点生产编排与可观测告警实测（M5.1）

- 已交付试点双副本部署编排与配置：[compose.pilot.yml](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/compose.pilot.yml)、[nginx.pilot.conf](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/nginx.pilot.conf)、[postgres-wal.conf](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/postgres-wal.conf)（开启 `wal_level=replica`、`archive_mode=on`、`archive_timeout=300`）、[egress-allowlist.conf](file:///d:/agent/企业级汽车业务智能助手/deploy/pilot/egress-allowlist.conf)。
- `/metrics` 接口（[health.py](file:///d:/agent/企业级汽车业务智能助手/backend/app/api/v1/health.py) + [metrics.py](file:///d:/agent/企业级汽车业务智能助手/backend/app/core/metrics.py)）已实测暴露 `automind_http_requests_total`、`automind_http_request_duration_seconds`、`automind_qa_stage_duration_seconds`、`automind_ingestion_oldest_queued_seconds`、`automind_security_events_total` 与 `automind_budget_unknown_calls_ratio`，经自动化测试断言 **0 高基数 `tenant_id` / `project_id` / `request_id` 标签**。
- 使用官方镜像 `prom/prometheus:v2.55.1` 执行 `promtool check rules /rules/alert_rules.yml` 与 `promtool test rules /rules/alert_rules_test.yml`，**全部 5 条告警规则（4 类告警：5xx 失败率、问答/列表 P95 延迟、导入队列积压 >10m、越权/外发/冻结阻断）均真实触发并通过单元仿真校验（`SUCCESS`）**。

---

## 2. 10 万切片规模离线评测与 20 并发混合压测实测（M5.2）

> [!NOTE]
> **模型口径说明**：本轮实测使用确定性本地 `FakeProvider`（Round 1）与 `FakeProvider + 700ms 模拟外部模型 RTT`（Round 2）测量本地系统底座开销与混合并发行为；接入企业真实外发试点模型端点前，须在 Staging 环境按相同脚本（[m5_load_test.py](file:///d:/agent/企业级汽车业务智能助手/scripts/m5_load_test.py)）复跑真实端点轮次。

### 2.1 10 万切片规模离线评测（`2 租户 / 4 项目 / 100,000 切片`）
执行 `populate-100k` 注入 `100,000` 条切片并刷新 `ANALYZE` 后，运行 54 题冻结集 `uv run --project backend automind eval`（退出码 `0`）：
- **Recall@5**：`1.0`（门槛 `≥ 0.80`）
- **要点正确率**：`85.71%`（`0.8571`，门槛 `≥ 80%`）
- **不可答题/冲突题拒答率**：`100%`（`1.0`，门槛 `≥ 90%`）
- **Prompt Injection 穿透次数**：`0`（门槛 `0`）

### 2.2 20 并发虚拟用户 + 2 导入 Worker 混合压测（70% 读 + 30% 问答）

| 压测轮次 | 数据库切片规模 | 总请求 / 失败数 | 在线可用率 | 吞吐 RPS | 列表 P50 / P95 / P99 | 问答端到端 P50 / P95 / P99 | 后台 2 Worker 导入 | 跨租户泄露 |
|---|---|---|---|---|---|---|---|---|
| **Round 1** (`FakeProvider` 本地底座，预热 10s / 计量 45s) | `99,948` | `2863` / `1` | **99.965%** | **63.62** | `94.0` / **157.0** / `188.45` ms | `609.0` / **875.0** / `1068.55` ms | `18` 次上传，`0` 失败（均值 `3946.78 ms`） | **0 次** |
| **Round 2** (模拟外部 RTT `+700ms`，预热 5s / 计量 30s) | `99,948` | `1371` / `0` | **100.0%** | **45.70** | `63.0` / **297.0** / `547.0` ms | `1016.0` / **1512.75** / `1656.52` ms | `11` 次上传，`0` 失败（均值 `4470.18 ms`） | **0 次** |

- **100k 规模数据库向量检索 `EXPLAIN (ANALYZE, BUFFERS)` 实测**：Planning Time `0.922–1.059 ms`，Execution Time `140.266–160.631 ms`（在窄项目 RLS 过滤 + `published_version_id` + `is_selected` 条件下返回 Top 20）。
- **硬预算与模型计量窗口观测**：Round 1 窗口共记录 `10,657` 次模型调用（含 2 Worker 导入与 QA 改写/向量化/重排/生成），累计结算 `2,228,964` Tokens、`1,388,380` micro-cost（折合每百问含同期后台导入均值参考口径：`257,981.9` Tokens / `160,692.1` micro-cost；Round 2：`229,171.0` Tokens / `145,039.6` micro-cost）。

> *提示：完整 30 分钟长稳浸泡压测可在 Staging 环境执行 `uv run --project backend python scripts/m5_load_test.py run-load --warmup 300 --duration 1800`。*

---

## 3. 零停机 Expand 升级与回退演练实测（M5.3）

在独立 Staging 隔离库 `automind_staging_drill` 执行 [m5_upgrade_rollback_drill.py](file:///d:/agent/企业级汽车业务智能助手/scripts/m5_upgrade_rollback_drill.py)：
- `0005_m3_crossdim_indexes` → `0006_m5_dr_freeze_ledger` Expand 迁移耗时：**`1.782s`**；
- 升级期间持续并发旧版读/写操作：**`47` 次操作，`0` 次失败**；
- 模拟镜像异常回退至 `0005` 应用读写 `0006` Schema（无需立即 Contract）：**`10` 次验证操作，`0` 次失败**；
- `alembic downgrade 0005_m3_crossdim_indexes` 与再次 `upgrade 0006_m5_dr_freeze_ledger` 均一次性通过。

---

## 4. Stage 1 含尾部缺口破坏性灾备恢复演练实测（M5.4）

在独立隔离库 `automind_dr_drill` + 真实 S3 版本化对象存储执行 [m5_dr_drill.py](file:///d:/agent/企业级汽车业务智能助手/scripts/m5_dr_drill.py)：
1. **备份与破坏制造**：对含 `9` 个活跃文档版本（S3 `storage_version_id` 已落盘）的数据库执行真实 `pg_dump`；备份后撤权成员 `analyst_a1_2`（台账 `seq_no=1`）并撤下《拍卖交割手册》（台账 `seq_no=2`，保管人登记 `last_acked_seq=2`），随后**人为丢弃最后 1 条台账记录**（可见台账仅含 `seq_no=1`）。
2. **恢复、S3 校验与尾部缺口自动冻结**：
   - 使用 `pg_restore` 恢复至备份点并调用 `Stage1DRService.recover_and_reconcile(..., expected_last_seq=2)`：
   - S3 对象版本与 SHA-256 核验：`9` 个活跃发布版本全部通过（`s3_integrity_ok: true`）；
   - 强制清空全部 `auth_sessions`（`6` 条会话全部销毁，旧会话访问立即拒绝返回 `401 SESSION_EXPIRED`）；
   - 重放可见台账 `seq_no=1` 后检测到 `max_visible_seq(1) < expected_last_seq(2)`，**系统自动冻结全部受影响项目（Project A1 访问拦截返回 `503 PROJECT_FROZEN`）**。
3. **人工核对重建与解冻复测**：
   - 运维按清单手工补全《拍卖交割手册》撤下并执行 `unfreeze_project` 后重登核验：
   - 被撤权账号 `analyst_a1_2` 重登无法访问 Project A1；
   - 合法分析员 `analyst_a1_1` 重登后检索与文档列表均无法看到《拍卖交割手册》。
   - 本次隔离演练实测操作耗时：**实际 RPO 演练注入窗口 `0.26s`（生产配置 PG WAL 连续归档 `archive_timeout=300s` 即 ≤ 5 分钟归档周期，满足 ≤ 15 分钟设计基线）；实际恢复+核验+解冻 RTO 耗时 `0.91s`（小数据量隔离演练实测，远低于 4 小时基线）**。
