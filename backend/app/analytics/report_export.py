"""Render the saved snapshot without rereading live metrics."""

from io import BytesIO
from typing import Literal

import pymupdf
import xlsxwriter  # type: ignore[import-untyped]
from fastapi import Response

from app.analytics.disposition import BEIJING
from app.analytics.reports import BusinessReport

Format = Literal["md", "xlsx", "pdf"]


def download(r: BusinessReport, fmt: Format) -> Response:
    c = r.content
    status = "已分发" if r.published_at else "已审核" if r.reviewed_at else "待审核"
    title = f"{c.title}  V{r.version}  {status}"
    overview = [
        f"{c.start} 至 {r.period_end}   上期起始 {c.previous_start}",
        f"生成时间 {r.generated_at.astimezone(BEIJING):%Y-%m-%d %H:%M} 北京时间",
        f"报告编号 {r.id}",
        c.summary,
    ]
    sections = {
        "概览": overview,
        "核心指标变化": [
            f"{m.name}（{m.unit}）   {m.previous if m.previous is not None else '—'}"
            f"  →  {m.value if m.value is not None else '—'}"
            for m in c.metrics
        ],
        "业务分析": c.analysis,
        "风险": c.risks,
        "建议": c.actions,
        "来源与口径": c.sources,
    }
    if fmt == "md":
        lines = [f"# {title}"]
        for heading, items in sections.items():
            lines.extend(["", f"## {heading}", "", *["- " + s for s in items]])
        data = "\n".join(lines).encode()
        mime = "text/markdown"
    elif fmt == "xlsx":
        stream = BytesIO()
        with xlsxwriter.Workbook(stream, {"in_memory": True}) as book:
            sheet = book.add_worksheet(c.title)
            sheet.set_column(0, 3, 23)
            sheet.freeze_panes(1, 0)
            header = book.add_format({"bold": True, "font_color": "white", "bg_color": "#234480"})
            sheet.merge_range(0, 0, 0, 3, title, header)
            row = 1
            for name, items in sections.items():
                if name == "核心指标变化":
                    sheet.write_row(row, 0, ["核心指标", "单位", "上期", "本期"], header)
                    for m in c.metrics:
                        row += 1
                        sheet.write_row(row, 0, [m.name, m.unit, m.previous, m.value])
                else:
                    sheet.merge_range(row, 0, row, 3, name, header)
                    for item in items:
                        row += 1
                        sheet.merge_range(row, 0, row, 3, item)
                row += 1
        data = stream.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        def _wrap(line: str, width: float, fontsize: int) -> list[str]:
            if not line:
                return [""]
            lines: list[str] = []
            buf = ""
            for ch in line:
                if ch == "\n":
                    lines.append(buf)
                    buf = ""
                    continue
                candidate = buf + ch
                line_width = pymupdf.get_text_length(
                    candidate, fontname="china-s", fontsize=fontsize
                )
                if buf and line_width > width:
                    lines.append(buf)
                    buf = ch
                else:
                    buf = candidate
            if buf or not lines:
                lines.append(buf)
            return lines

        with pymupdf.open() as doc:
            page = doc.new_page()
            y = 48
            max_width = page.rect.width - 84
            for name, items in [(title, []), *sections.items()]:
                heading_size = 16 if name == title else 12
                if y + 30 > 790:
                    page = doc.new_page()
                    y = 48
                for hline in _wrap(name, max_width, heading_size):
                    if y > 790:
                        page = doc.new_page()
                        y = 48
                    page.insert_text(
                        (40, y),
                        hline,
                        fontsize=heading_size,
                        fontname="china-s",
                        color=(0.12, 0.27, 0.55),
                    )
                    y += 21
                for item in items:
                    for line in _wrap(item, max_width, 10):
                        if y > 790:
                            page = doc.new_page()
                            y = 48
                        page.insert_text((42, y), line, fontsize=10, fontname="china-s")
                        y += 17
                y += 9
            data = doc.tobytes(deflate=True)
        mime = "application/pdf"
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Content-Disposition": "attachment; "
            f'filename="{r.kind}-{r.period_end}-v{r.version}.{fmt}"',
            "Cache-Control": "private, no-store",
        },
    )
