"""Fingerprint source, fixtures and non-secret test configuration without a Git checkout."""

import json
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/pilot/artifacts/f15-opt2/baseline.json"
GROUPS = {
    "backend": [
        "backend/app",
        "backend/migrations",
        "backend/pyproject.toml",
        "backend/uv.lock",
        "backend/Dockerfile",
        "backend/alembic.ini",
    ],
    "frontend": [
        "frontend/src",
        "frontend/package.json",
        "frontend/package-lock.json",
        "frontend/vite.config.ts",
        "frontend/index.html",
        "frontend/Dockerfile",
    ],
    "configuration": ["deploy", ".env.example", "scripts/f15_env.ps1"],
    "datasets": [
        "backend/app/eval/frozen_m3_eval_set.json",
        "backend/app/cli/seed_fixtures.py",
        "backend/app/analytics/eval_text2sql.py",
        "docs/pilot/F14_mock.json",
        "scripts/m5_load_test.py",
        "scripts/f15_holdout.json",
    ],
    "models_and_prompts": [
        "backend/app/model_gateway",
        "backend/app/qa",
        "backend/app/agent",
        "backend/app/analytics/service.py",
    ],
    "tests": [
        "backend/tests",
        "frontend/e2e",
        "frontend/playwright.config.ts",
        "scripts/claim_review_smoke.py",
        "scripts/f15_pairs.py",
        "scripts/f15_quality.py",
        "scripts/f15_restore.ps1",
    ],
}


def fingerprint(paths: list[str]) -> dict[str, object]:
    files = {}
    for name in paths:
        root = ROOT / name
        for file in root.rglob("*") if root.is_dir() else [root]:
            if "__pycache__" in file.parts or file.is_dir() or file.name == ".env":
                continue
            files[file.relative_to(ROOT).as_posix()] = sha256(
                file.read_bytes()
            ).hexdigest()
    return {
        "files": len(files),
        "sha256": sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
    }


if __name__ == "__main__":
    result = {k: fingerprint(v) for k, v in GROUPS.items()}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists() and json.loads(OUT.read_text(encoding="utf-8")) != result:
        raise SystemExit(
            "Baseline drift. Archive the previous results before a new acceptance run."
        )
    OUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("F15 baseline verified")
