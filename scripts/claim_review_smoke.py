"""Run the local Playwright warranty checks against one disposable development claim."""

import asyncio
import os
import sys
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.cli.main import DEMO_USERS, PROJECT_A1_ID, TENANT_A_ID
from app.core.config import get_settings
from app.core.db import create_engine


async def main() -> int:
    settings = get_settings()
    if settings.app_env != "development":
        raise RuntimeError("Development only")
    isolated = settings.migrator_database_url.endswith("@127.0.0.1:35432/automind")
    base_url = "http://127.0.0.1:35880" if isolated else "http://127.0.0.1:28080"
    engine = create_engine(settings.migrator_database_url)
    claim_id = uuid4()
    number = "F6-E2E-" + claim_id.hex[:16]
    params = {"id": claim_id, "number": number, "tid": TENANT_A_ID, "pid": PROJECT_A1_ID,
              "order_id": uuid4(), "order_no": "WO-F15-"+claim_id.hex[:12].upper(),
              "uid": DEMO_USERS[3][0]}
    try:
        async with engine.begin() as conn:
            if isolated:
                await conn.execute(text("""
                    INSERT INTO public.after_sales_work_orders
                    (id,tenant_id,project_id,order_no,vin,issue_type,priority,description,
                     estimated_cost_yuan,created_by,status)
                    VALUES (:order_id,:tid,:pid,:order_no,'LSVAM2026E9000102',
                       'battery_check','normal','F15 测试维修记录',200,:uid,'closed')
                """), params)
            await conn.execute(text("""
                INSERT INTO public.analytics_warranty_claims
                    (id, tenant_id, project_id, claim_no, vin, model_name, claim_category,
                     claim_amount_yuan, status, reported_at)
                VALUES (:id,:tid,:pid,:number,'LSVAM2026E9000102','AM-E9 2025款 四驱性能版',
                        'battery_three_electric',1200,'open','2026-11-22')
            """), params)
        process = await asyncio.create_subprocess_exec(
            "node", "node_modules/@playwright/test/cli.js", "test",
            *([] if isolated else ["-g", "质保理赔", "--timeout=50000"]), cwd=ROOT / "frontend",
            env={**os.environ, "E2E_BASE_URL": base_url, "E2E_CLAIM_NUMBER": number},
        )
        return await process.wait()
    finally:
        async with engine.begin() as conn:
            if isolated:
                await conn.execute(text("""
                    DELETE FROM public.after_sales_work_orders
                    WHERE id=:order_id AND order_no=:order_no AND project_id=:pid
                """), params)
            await conn.execute(text("DELETE FROM public.claim_reviews WHERE claim_id=:id"), params)
            await conn.execute(text("""
                DELETE FROM public.analytics_warranty_claims WHERE id=:id AND claim_no=:number
            """), params)
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
