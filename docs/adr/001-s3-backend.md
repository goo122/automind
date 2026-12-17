# ADR-001: 冻结 S3 兼容对象存储契约及本地开发镜像选型

- **日期**：2026-12-06
- **状态**：已采纳（M0 基线）
- **关联文档**：[AutoMind_技术设计方案_v1.0_最终版.md](../../AutoMind_技术设计方案_v1.0_最终版.md) §2.1、§5.1、§9.1

## 背景

AutoMind 需要对企业上传文档的原件实施**不可变版本化存储、按版本读取与撤下后按指定版本物理擦除**。v0.4 初稿曾在本地编排中绑定 MinIO，但上游 `minio/minio` 社区仓库已于 2026-04-25 正式归档并停止安全维护。

## 决策

1. **后端冻结标准 S3 兼容契约（而非绑定 MinIO）**：
   - 业务代码统一依赖 `app.core.storage.ObjectStorage` Protocol，核心实现 `S3ObjectStorage` 基于标准 S3 API（`boto3`）。
   - 所有写入必须返回并持久化 `(storage_key, storage_version_id, checksum_sha256, size_bytes)`；所有读取和删除均显式携带 `version_id`。
2. **本地开发镜像选型（`rustfs/rustfs:1.0.7`）**：
   - 本地 `deploy/compose.dev.yml` 固定使用 `rustfs/rustfs:1.0.7`（Apache 2.0 许可，活跃维护，原生支持 S3 `PutBucketVersioning` 与按 `VersionId` 精确物理删除），并允许通过 `.env` 的 `S3_IMAGE` 切换其他兼容镜像。
3. **企业试点与生产选型门禁**：
   - 进入 M5 试点前，运维负责人必须登记拟用企业 S3 后端的**镜像/服务来源、固定版本、维护支持方、安全补丁承诺、升级窗口及数据迁出路径**（如基于 S3 清单与 `VersionId` 的全量校验迁移）。
   - 任何拟用 S3 实现必须通过 `scripts/s3_smoke.py` 的完整版本化读写删冒烟测试，否则仅标记为本地通过，不准许试点放行。

## 后果

- 正面：彻底摆脱单厂商归档风险，开发/试点/生产共享同一 `S3ObjectStorage` 逻辑。
- 约束：部分极简本地 S3 模拟器不支持 Bucket Versioning，严禁未经 `scripts/s3_smoke.py` 验通即用于开发或测试。
