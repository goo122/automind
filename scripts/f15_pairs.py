"""Summarise paired pilot observations. No names, VINs or customer details."""

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

TARGETS = {
    "运营库存分析": 40,
    "查定录入": 50,
    "售后工单创建": 40,
    "质保材料审核": 35,
    "交割材料核对": 30,
    "经营报表制作": 70,
    "制度变更核对": 50,
}
METRICS = ("活跃秒", "等待秒", "差错数", "返工数", "遗漏数")
FIELDS = [mode + metric for mode in ("人工", "辅助") for metric in METRICS]


def summarize(path: Path) -> dict[str, dict[str, object]]:
    pairs = defaultdict(list)
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["岗位任务", "脱敏配对编号", *FIELDS]:
            raise ValueError("模板列名或顺序有误")
        for i, row in enumerate(reader, 2):
            job = row["岗位任务"]
            code = (row["脱敏配对编号"] or "").strip()
            if job not in TARGETS or None in row:
                raise ValueError(f"第 {i} 行岗位或字段数量有误")
            if not code and not any(row[f] for f in FIELDS):
                continue
            if not code or (job, code) in seen:
                raise ValueError(f"第 {i} 行缺少编号或重复配对")
            seen.add((job, code))
            if not all((row[f] or "").isdecimal() for f in FIELDS):
                raise ValueError(f"第 {i} 行要求完整的非负整数记录")
            counts = [int(row[f]) for f in FIELDS]
            if not counts[0] or not counts[5]:
                raise ValueError(f"第 {i} 行双方活跃耗时必须大于零")
            pairs[job].append(counts)
    result = {}
    for job, goal in TARGETS.items():
        rows = pairs[job]
        stats: dict[str, object] = {"配对数": len(rows), "目标降幅百分比": goal}
        if rows:
            totals = [sum(col) for col in zip(*rows, strict=True)]
            stats["活跃耗时降幅百分比"] = round((1 - totals[5] / totals[0]) * 100, 2)
            stats["合计"] = dict(zip(FIELDS, totals, strict=True))
        else:
            stats["状态"] = "待采集"
        result[job] = stats
    return result


if __name__ == "__main__":
    print(json.dumps(summarize(Path(sys.argv[1])), ensure_ascii=False, indent=2))
