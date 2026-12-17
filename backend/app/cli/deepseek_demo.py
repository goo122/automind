"""Enable and verify DeepSeek on the seeded A1 development project."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from app.cli.main import DEMO_PASSWORD, DEMO_USERS, PROJECT_A1_ID, TENANT_A_ID
from app.core.config import get_settings
from app.model_gateway.gateway import DEEPSEEK_CHAT_PROFILE_ID
from app.model_gateway.schemas import UpdateProjectAiSettingsRequest


def _data(response: httpx.Response) -> Any:
    if not response.is_success:
        try:
            code = response.json()["error"]["code"]
        except (ValueError, KeyError, TypeError):
            code = "unexpected response"
        raise RuntimeError(f"{response.request.url.path}: HTTP {response.status_code} ({code})")
    return response.json()["data"]


def verify_demo(client: httpx.Client) -> str:
    base = f"/api/v1/tenants/{TENANT_A_ID}/projects/{PROJECT_A1_ID}"
    settings_path = f"{base}/ai-settings"
    login = _data(
        client.post(
            "/api/v1/auth/login",
            json={
                "email": DEMO_USERS[3][1],
                "password": DEMO_PASSWORD,
            },
        )
    )
    client.headers["Authorization"] = f"Bearer {login['access_token']}"
    target = str(DEEPSEEK_CHAT_PROFILE_ID)
    profiles = _data(client.get(f"{base}/model-profiles"))
    if not any(
        p["id"] == target and p["provider"] == "deepseek" and p["enabled"] for p in profiles
    ):
        raise RuntimeError("The A1 project has no enabled DeepSeek grant")
    kbs = _data(client.get(f"{base}/knowledge-bases", params={"page_size": 100}))
    kb = next((kb for kb in kbs["items"] if kb["name"] == "华东二手车拍卖业务知识库"), None)
    if kb is None:
        raise RuntimeError("Seeded A1 automotive knowledge base missing")
    current = _data(client.get(settings_path))
    previous = UpdateProjectAiSettingsRequest.model_validate(current).model_dump(mode="json")
    changed = None
    if previous["chat_profile_id"] != target:
        changed = _data(
            client.put(
                settings_path,
                headers={"If-Match": str(current["revision"])},
                json={**previous, "chat_profile_id": target},
            )
        )
    try:
        answer = _data(
            client.post(
                f"{base}/knowledge-bases/{kb['id']}/query",
                headers={"Idempotency-Key": str(uuid4())},
                json={"question": "AM-X7 2026款前驱动电机总成的料号是什么？"},
            )
        )
        model = answer.get("model_revision") or ""
        if not (
            model.lower().startswith("deepseek")
            and answer["status"] == "active"
            and answer["citations"]
            and "AX7-MTR-2026A" in (answer["answer"] or "")
        ):
            raise RuntimeError("DeepSeek did not return the expected cited A1 part number")
    except Exception:
        if changed is not None:
            _data(
                client.put(
                    settings_path, headers={"If-Match": str(changed["revision"])}, json=previous
                )
            )
        raise
    return f"A1 verified: model={model}, part=AX7-MTR-2026A, citations={len(answer['citations'])}"


if __name__ == "__main__":
    if get_settings().app_env != "development":
        raise SystemExit("This command requires the development environment")
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=45, trust_env=False) as client:
        print(verify_demo(client))
