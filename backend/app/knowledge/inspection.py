"""Map a published, human-reviewed inspection sheet to a single inventory record."""

import json
import re
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.service import VerifiedContext
from app.core.errors import AppError


class InspectionFields(BaseModel):
    mileage_km: int | None = None
    condition_grade: str | None = None
    battery_soh: Decimal | None = None


class InspectionPreview(BaseModel):
    vin: str
    vehicle: str
    version_id: UUID
    updated_at: datetime
    current: InspectionFields
    proposed: InspectionFields
    applied: bool


def invalid_sheet() -> AppError:
    return AppError(status_code=422, code="INSPECTION_INVALID", message="Check inspection fields")


def parse_inspection(report: str) -> tuple[str, InspectionFields]:
    labels = {
        "vin": r"(?:车辆识别代号\s*)?VIN|车架号",
        "mileage_km": r"(?:表显|行驶)?里程",
        "condition_grade": r"车况(?:评级|等级)",
        "battery_soh": r"(?:动力电池\s*|电池\s*)?SOH(?:\s*检测值)?",
    }
    formats = {
        "vin": r"([A-HJ-NPR-Z0-9]{17})",
        "mileage_km": r"([0-9]{1,9})\s*(?:km|公里)",
        "condition_grade": r"([A-D])级?",
        "battery_soh": r"([0-9]{1,3}(?:\.[0-9]{1,2})?)\s*[%％](?:（[^）]*）)?",
    }
    values: dict[str, str] = {}
    for line in report.splitlines():
        label, separator, value = line.lstrip(" -*\t").replace("：", ":").partition(":")
        if not separator:
            continue
        for field, pattern in labels.items():
            if re.fullmatch(pattern, label.strip(), re.I):
                match = re.fullmatch(formats[field], value.strip(), re.I)
                if not match or field in values:
                    raise invalid_sheet()
                values[field] = match[1].upper()
    vin = values.pop("vin", None)
    identifiers = re.findall(r"(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])", report.upper())
    if not vin or set(identifiers) != {vin} or not values:
        raise invalid_sheet()
    fields = InspectionFields.model_validate(values)
    if fields.battery_soh is not None and fields.battery_soh > 100:
        raise invalid_sheet()
    return vin, fields


async def inspect_report(
    session: AsyncSession,
    ctx: VerifiedContext,
    kb_id: UUID,
    review_id: UUID,
    confirmation: InspectionPreview | None,
    request_id: str,
) -> InspectionPreview:
    report = (
        (
            await session.execute(
                text("""
        SELECT r.reviewed_text, r.version_id, r.document_id, r.engine
        FROM public.ocr_review_tasks r
        JOIN public.documents d ON d.id = r.document_id AND d.kb_id = r.kb_id
        JOIN public.document_versions v ON v.id = r.version_id AND v.document_id = d.id
        WHERE r.id = :rid AND r.kb_id = :kb AND r.status = 'published'
          AND r.processed_pages = r.page_count AND r.reviewer_id IS NOT NULL
          AND d.status = 'active' AND d.published_version_id = v.id
          AND d.desired_version_id = v.id AND v.status = 'published'
          AND v.category IN ('inspection', '查定报告', '车辆查定')
        FOR SHARE OF d, r
    """),
                {"rid": review_id, "kb": kb_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if not report or not report["reviewed_text"]:
        raise AppError(status_code=409, code="INSPECTION_SOURCE", message="Report unavailable")
    vin, proposed = parse_inspection(report["reviewed_text"])
    rows = (
        (
            await session.execute(
                text("""
        SELECT id, brand, model_name, fuel_type, mileage_km, condition_grade, battery_soh,
               updated_at, status FROM public.analytics_vehicle_inventory
        WHERE upper(vin) = :vin LIMIT 2 FOR UPDATE
    """),
                {"vin": vin},
            )
        )
        .mappings()
        .all()
    )
    if len(rows) != 1 or rows[0]["status"] not in ("in_stock", "in_auction"):
        raise AppError(status_code=409, code="INSPECTION_VEHICLE", message="Check vehicle")
    row = rows[0]
    if proposed.battery_soh is not None and row["fuel_type"] == "ice":
        raise invalid_sheet()
    current = InspectionFields.model_validate(dict(row))
    merged = current.model_copy(update=proposed.model_dump(exclude_none=True))
    applied = (
        await session.execute(
            text("""
        SELECT EXISTS(SELECT 1 FROM public.audit_events
          WHERE action = 'inspection.applied' AND resource_id = :rid)
    """),
            {"rid": review_id},
        )
    ).scalar_one()
    preview = InspectionPreview(
        vin=vin,
        vehicle=f"{row['brand']} {row['model_name']}",
        version_id=report["version_id"],
        updated_at=row["updated_at"],
        current=current,
        proposed=merged,
        applied=applied,
    )
    if confirmation is None or applied or current == merged:
        return preview
    if report["engine"] == "mock_paddle_ocr_v1":
        raise AppError(status_code=409, code="INSPECTION_SAMPLE", message="Preview only")
    if confirmation != preview:
        raise AppError(status_code=409, code="BUSINESS_STATE_CHANGED", message="Refresh preview")
    if merged.mileage_km is not None and merged.mileage_km < row["mileage_km"]:
        raise invalid_sheet()
    pending = (
        await session.execute(
            text("""
        SELECT EXISTS(SELECT 1 FROM public.agent_tool_approvals
          WHERE tool_name = 'adjust_vehicle_reserve_price' AND status = 'pending_approval'
            AND (expires_at IS NULL OR expires_at > now()) AND upper(arguments_json->>'vin') = :vin)
    """),
            {"vin": vin},
        )
    ).scalar_one()
    if pending:
        raise AppError(status_code=409, code="INSPECTION_PENDING_PRICE", message="Pending price")
    await session.execute(
        text("""
        UPDATE public.analytics_vehicle_inventory SET mileage_km = :mileage_km,
            condition_grade = :condition_grade, battery_soh = :battery_soh, updated_at = now()
        WHERE id = :id
    """),
        {**merged.model_dump(), "id": row["id"]},
    )
    await session.execute(
        text("""
        INSERT INTO public.audit_events (tenant_id, project_id, actor_id, action, resource_type,
            resource_id, result, request_id, metadata_json)
        VALUES (:tid, :pid, :actor, 'inspection.applied', 'ocr_review', :rid,
            'succeeded', :request_id, CAST(:changes AS jsonb))
    """),
        {
            "tid": ctx.tenant_id,
            "pid": ctx.project_id,
            "actor": ctx.user_id,
            "rid": review_id,
            "request_id": request_id,
            "changes": json.dumps(
                {
                    "document_id": str(report["document_id"]),
                    "version_id": str(report["version_id"]),
                    "vehicle_id": str(row["id"]),
                    "before": current.model_dump(mode="json"),
                    "after": merged.model_dump(mode="json"),
                }
            ),
        },
    )
    return preview.model_copy(update={"applied": True, "current": merged})
