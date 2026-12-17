# Alembic 迁移规范与非事务并发索引模板

1. 所有迁移脚本仅由 `automind_migrator` 执行（运行时账号 `automind_api` 与 `automind_worker` 无 DDL 权限）。
2. 表结构变更（`Expand` -> `Backfill` -> `Switch` -> `Contract`）与 `CREATE INDEX CONCURRENTLY` **必须拆分为独立迁移文件**。
3. 并发建索引（如 pgvector HNSW / halfvec 部分表达式索引）必须使用非事务块并在之后检查 `pg_index.indisvalid`：

```python
def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            \"\"\"
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_chunks_hnsw_space_example
              ON document_chunks USING hnsw ((embedding::vector(1024)) vector_cosine_ops)
              WHERE embedding_space_id = '00000000-0000-0000-0000-000000000101'
                AND embedding_dimension = 1024;
            \"\"\"
        )
    # 校验索引有效性（indisvalid = true），失败时必须 DROP INDEX CONCURRENTLY 后重试
```
