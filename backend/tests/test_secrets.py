"""backend/tests/test_secrets.py — Per-user Gemini Secrets, model wiring, and observability tests."""

from __future__ import annotations

import uuid

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from app.agents import llm
from app.core.database import get_db
from app.core.secret_crypto import (
    decrypt_secret,
    encrypt_secret,
    fingerprint_api_key,
    mask_api_key,
)


async def _create_user_headers(client) -> dict[str, str]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": f"secuser_{suffix}",
            "email": f"sec_{suffix}@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert resp.status_code == 201
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_secret_crypto_roundtrip_and_masking():
    raw = "AIzaSyExampleSecretKey1234567890"
    encrypted = encrypt_secret(raw, secret_key="unit-test-secret-key")
    assert encrypted.startswith("v1:")
    assert raw not in encrypted
    assert decrypt_secret(encrypted, secret_key="unit-test-secret-key") == raw
    assert mask_api_key(raw) == "AIza••••7890"
    assert len(fingerprint_api_key(raw)) == 12

    tampered = encrypted[:-2] + ("AA" if not encrypted.endswith("AA") else "BB")
    with pytest.raises(ValueError):
        decrypt_secret(tampered, secret_key="unit-test-secret-key")


@pytest.mark.asyncio
async def test_secrets_endpoints_require_auth(client):
    assert (await client.get("/api/v1/secrets/gemini")).status_code == 403
    assert (
        await client.put(
            "/api/v1/secrets/gemini",
            json={"api_key": "AIzaSyTestKey1234567890"},
        )
    ).status_code == 403
    assert (await client.get("/api/v1/secrets/observability")).status_code == 403


@pytest.mark.asyncio
async def test_save_edit_replace_and_delete_gemini_secret(client):
    headers = await _create_user_headers(client)

    initial = await client.get("/api/v1/secrets/gemini", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["has_key"] is False
    assert initial.json()["status"] == "not_configured"

    first_key = "AIzaSyFirstPersonalKey9876"
    saved = await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={
            "api_key": first_key,
            "label": "Free Key #1",
            "free_tier_token_limit": 100000,
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["has_key"] is True
    assert body["status"] == "active"
    assert body["masked_key"] == "AIza••••9876"
    assert body["label"] == "Free Key #1"
    assert body["free_tier_token_limit"] == 100000
    assert first_key not in saved.text

    # Confirm encrypted storage in MongoDB
    me = (await client.get("/api/v1/auth/me", headers=headers)).json()
    stored = await get_db().user_secrets.find_one({"user_id": me["id"]})
    assert stored is not None
    assert stored["encrypted_key"] != first_key
    assert decrypt_secret(stored["encrypted_key"]) == first_key

    # Partial edit of label & budget without replacing key
    patched = await client.patch(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={"label": "Renamed Free Key", "free_tier_token_limit": 150000},
    )
    assert patched.status_code == 200
    assert patched.json()["label"] == "Renamed Free Key"
    assert patched.json()["free_tier_token_limit"] == 150000
    assert patched.json()["key_fingerprint"] == body["key_fingerprint"]

    # Replace with a second key
    second_key = "AIzaSySecondPersonalKey4321"
    replaced = await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={"api_key": second_key, "label": "Free Key #2"},
    )
    assert replaced.status_code == 200
    assert replaced.json()["masked_key"] == "AIza••••4321"
    assert replaced.json()["key_fingerprint"] != body["key_fingerprint"]
    assert replaced.json()["status"] == "active"

    # Delete key
    deleted = await client.delete("/api/v1/secrets/gemini", headers=headers)
    assert deleted.status_code == 204
    after = await client.get("/api/v1/secrets/gemini", headers=headers)
    assert after.json()["has_key"] is False
    assert after.json()["status"] == "not_configured"


@pytest.mark.asyncio
async def test_user_gemini_key_is_used_as_model_key_and_reflected_in_models_status(
    client, monkeypatch
):
    headers = await _create_user_headers(client)
    user_key = "AIzaSyModelExecutionKey5555"

    save_resp = await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={"api_key": user_key, "label": "My Active Key"},
    )
    assert save_resp.status_code == 200

    # /agents/models should report the user's secret key as active source
    models_resp = await client.get("/api/v1/agents/models", headers=headers)
    assert models_resp.status_code == 200
    models_body = models_resp.json()
    assert models_body["agent1"]["available"] is True
    assert models_body["agent1"]["source"] == "user_secret"
    assert models_body["agent1"]["masked_key"] == "AIza••••5555"

    captured_api_keys: list[str | None] = []

    def fake_chat_builder(*, temperature: float = 0.2, max_tokens: int = 1024, api_key=None):
        from app.services.secrets_service import get_effective_gemini_api_key

        resolved = api_key or get_effective_gemini_api_key()
        captured_api_keys.append(resolved)
        return RunnableLambda(
            lambda _msgs: AIMessage(
                content='{"rewritten": "Engineered APIs cutting latency by 40%", "action_verb": "Engineered", "confidence": 0.92, "method": "XYZ"}',
                usage_metadata={
                    "input_tokens": 110,
                    "output_tokens": 45,
                    "total_tokens": 155,
                },
            )
        )

    monkeypatch.setattr(llm, "build_chat_model", fake_chat_builder)

    resp = await client.post(
        "/api/v1/agents/rewrite-bullet",
        headers=headers,
        json={"bullet": "Worked on backend APIs", "job_role": "Backend Engineer"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "done"
    assert data["fallback_used"] is False
    assert data["result"]["rewritten"] == "Engineered APIs cutting latency by 40%"
    assert captured_api_keys == [user_key]


@pytest.mark.asyncio
async def test_observability_tracks_tokens_block_events_and_key_rotation(
    client, monkeypatch
):
    headers = await _create_user_headers(client)
    key_one = "AIzaSyQuotaKeyOne0001"
    key_two = "AIzaSyFreshKeyTwo0002"

    # 1. Save Key #1
    put_resp = await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={
            "api_key": key_one,
            "label": "Free Tier Key #1",
            "free_tier_token_limit": 500,
        },
    )
    assert put_resp.status_code == 200

    state = {"mode": "ok", "seen_keys": []}

    def fake_chat_builder(*, temperature: float = 0.2, max_tokens: int = 1024, api_key=None):
        from app.services.secrets_service import get_effective_gemini_api_key

        resolved = api_key or get_effective_gemini_api_key()
        state["seen_keys"].append(resolved)

        def _invoke(_msgs):
            if state["mode"] == "quota_exceeded":
                raise RuntimeError("429 RESOURCE_EXHAUSTED: Free tier quota exceeded for this API key")
            tokens = (120, 80, 200) if resolved == key_one else (50, 30, 80)
            return AIMessage(
                content='{"rewritten": "Built resilient microservices reducing errors by 30%", "action_verb": "Built", "confidence": 0.9, "method": "XYZ"}',
                usage_metadata={
                    "input_tokens": tokens[0],
                    "output_tokens": tokens[1],
                    "total_tokens": tokens[2],
                },
            )

        return RunnableLambda(_invoke)

    monkeypatch.setattr(llm, "build_chat_model", fake_chat_builder)

    # 2. Successful call on Key #1 (200 tokens)
    ok_resp = await client.post(
        "/api/v1/agents/rewrite-bullet",
        headers=headers,
        json={"bullet": "Made microservices", "job_role": "SRE"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "done"

    # 3. Quota exhausted / blocked call on Key #1
    state["mode"] = "quota_exceeded"
    blocked_resp = await client.post(
        "/api/v1/agents/rewrite-bullet",
        headers=headers,
        json={"bullet": "Maintained pipelines", "job_role": "SRE"},
    )
    assert blocked_resp.status_code == 200
    assert blocked_resp.json()["status"] == "failed"
    assert "quota" in blocked_resp.json()["error"].lower()

    # Key #1 should now be marked blocked
    secret_after_block = (await client.get("/api/v1/secrets/gemini", headers=headers)).json()
    assert secret_after_block["status"] == "blocked"
    assert secret_after_block["blocked_at"] is not None
    assert secret_after_block["block_count"] == 1
    assert secret_after_block["tokens_consumed_current_key"] == 200

    # Calling again while blocked fails immediately without invoking Google model
    calls_before = len(state["seen_keys"])
    blocked_again = await client.post(
        "/api/v1/agents/rewrite-bullet",
        headers=headers,
        json={"bullet": "Another bullet", "job_role": "SRE"},
    )
    assert blocked_again.json()["status"] == "failed"
    assert len(state["seen_keys"]) == calls_before

    # 4. Edit/Replace with Key #2 and start again
    state["mode"] = "ok"
    rotated = await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={"api_key": key_two, "label": "Fresh Key #2", "free_tier_token_limit": 500},
    )
    assert rotated.status_code == 200
    assert rotated.json()["status"] == "active"
    assert rotated.json()["blocked_at"] is None
    assert rotated.json()["tokens_consumed_current_key"] == 0

    # 5. Successful call on Key #2 (80 tokens)
    ok_key2 = await client.post(
        "/api/v1/agents/rewrite-bullet",
        headers=headers,
        json={"bullet": "Optimized DB queries", "job_role": "Backend Engineer"},
    )
    assert ok_key2.status_code == 200
    assert ok_key2.json()["status"] == "done"
    assert state["seen_keys"][-1] == key_two

    # 6. Check Observability (All Keys)
    obs_all = (await client.get("/api/v1/secrets/observability?scope=all", headers=headers)).json()
    assert obs_all["summary"]["total_tokens"] == 280
    assert obs_all["summary"]["current_key_tokens"] == 80
    assert obs_all["summary"]["blocked_events_count"] == 1
    assert obs_all["summary"]["key_status"] == "active"
    assert len(obs_all["timeline"]) == 3
    assert obs_all["timeline"][0]["status"] == "success"
    assert obs_all["timeline"][0]["cumulative_tokens"] == 200
    assert obs_all["timeline"][1]["status"] == "blocked"
    assert obs_all["timeline"][2]["status"] == "success"
    assert obs_all["timeline"][2]["cumulative_tokens"] == 280
    assert len(obs_all["key_history"]) == 2

    # 7. Check Observability (Current Key Only)
    obs_cur = (await client.get("/api/v1/secrets/observability?scope=current", headers=headers)).json()
    assert obs_cur["summary"]["total_tokens"] == 80
    assert obs_cur["summary"]["blocked_events_count"] == 0
    assert len(obs_cur["timeline"]) == 1


@pytest.mark.asyncio
async def test_reactivate_blocked_gemini_key(client, monkeypatch):
    headers = await _create_user_headers(client)
    await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={"api_key": "AIzaSyTempBlockedKey7777"},
    )

    monkeypatch.setattr(
        llm,
        "build_chat_model",
        lambda **_kwargs: RunnableLambda(
            lambda _msgs: (_ for _ in ()).throw(RuntimeError("429 Rate limit exceeded"))
        ),
    )

    await client.post(
        "/api/v1/agents/rewrite-bullet",
        headers=headers,
        json={"bullet": "Built CLI tool", "job_role": "Engineer"},
    )
    assert (await client.get("/api/v1/secrets/gemini", headers=headers)).json()["status"] == "blocked"

    reactivated = await client.post("/api/v1/secrets/gemini/reactivate", headers=headers)
    assert reactivated.status_code == 200
    assert reactivated.json()["status"] == "active"
    assert reactivated.json()["blocked_at"] is None


@pytest.mark.asyncio
async def test_generate_summary_uses_user_secret_and_surfaces_block_error(client, monkeypatch):
    headers = await _create_user_headers(client)
    user_key = "AIzaSySummaryKey8888"
    await client.put(
        "/api/v1/secrets/gemini",
        headers=headers,
        json={"api_key": user_key},
    )

    seen_keys: list[str | None] = []

    def fake_chat_builder(*, temperature: float = 0.2, max_tokens: int = 1024, api_key=None):
        from app.services.secrets_service import get_effective_gemini_api_key

        seen_keys.append(api_key or get_effective_gemini_api_key())
        return RunnableLambda(
            lambda _msgs: (_ for _ in ()).throw(RuntimeError("429 RESOURCE_EXHAUSTED: quota over"))
        )

    monkeypatch.setattr(llm, "build_chat_model", fake_chat_builder)

    resp = await client.post(
        "/api/v1/agents/generate-summary",
        headers=headers,
        json={
            "job_role": "Backend Engineer",
            "job_description": "Build Python FastAPI services",
            "seniority": "senior",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "failed"
    assert "quota" in resp.json()["error"].lower()
    assert seen_keys == [user_key]
    assert (await client.get("/api/v1/secrets/gemini", headers=headers)).json()["status"] == "blocked"


@pytest.mark.asyncio
async def test_groq_endpoints_require_auth(client):
    assert (await client.get("/api/v1/secrets/groq")).status_code == 403
    assert (
        await client.put(
            "/api/v1/secrets/groq",
            json={"api_key": "gsk_TestGroqKey1234567890"},
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_save_edit_replace_and_delete_groq_secret(client):
    headers = await _create_user_headers(client)

    initial = await client.get("/api/v1/secrets/groq", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["has_key"] is False
    assert initial.json()["status"] == "not_configured"

    first_key = "gsk_TestFirstGroqKey9876"
    saved = await client.put(
        "/api/v1/secrets/groq",
        headers=headers,
        json={
            "api_key": first_key,
            "label": "Groq Free Key #1",
            "model": "llama-3.1-8b-instant",
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["has_key"] is True
    assert body["status"] == "active"
    assert body["masked_key"] == "gsk_••••9876"
    assert body["label"] == "Groq Free Key #1"
    assert body["model"] == "llama-3.1-8b-instant"
    assert first_key not in saved.text

    # Confirm encrypted storage in MongoDB (groq_ prefixed fields)
    me = (await client.get("/api/v1/auth/me", headers=headers)).json()
    stored = await get_db().user_secrets.find_one({"user_id": me["id"]})
    assert stored is not None
    assert stored["groq_encrypted_key"] != first_key

    # Partial edit: change model only
    patched = await client.patch(
        "/api/v1/secrets/groq",
        headers=headers,
        json={"model": "mixtral-8x7b-32768"},
    )
    assert patched.status_code == 200
    assert patched.json()["model"] == "mixtral-8x7b-32768"
    assert patched.json()["key_fingerprint"] == body["key_fingerprint"]

    # Replace with a second key
    second_key = "gsk_TestSecondGroqKey4321"
    replaced = await client.put(
        "/api/v1/secrets/groq",
        headers=headers,
        json={"api_key": second_key, "label": "Groq Free Key #2"},
    )
    assert replaced.status_code == 200
    assert replaced.json()["masked_key"] == "gsk_••••4321"
    assert replaced.json()["key_fingerprint"] != body["key_fingerprint"]
    assert replaced.json()["status"] == "active"

    # Delete key
    deleted = await client.delete("/api/v1/secrets/groq", headers=headers)
    assert deleted.status_code == 204
    after = await client.get("/api/v1/secrets/groq", headers=headers)
    assert after.json()["has_key"] is False
    assert after.json()["status"] == "not_configured"
