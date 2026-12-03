from __future__ import annotations

import pytest

from dang.chat.auth import ChatAuthenticationError, FirebaseTokenVerifier


@pytest.mark.asyncio
async def test_firebase_verifier_checks_token_with_configured_project(monkeypatch):
    captured = {}

    def verify(token, request, *, audience):
        captured["token"] = token
        captured["audience"] = audience
        return {"uid": "firebase-user-123"}

    monkeypatch.setattr("dang.chat.auth.id_token.verify_firebase_token", verify)
    verifier = FirebaseTokenVerifier("dang-firebase-project")

    assert await verifier.verify("signed-id-token") == "firebase-user-123"
    assert captured == {
        "token": "signed-id-token",
        "audience": "dang-firebase-project",
    }


@pytest.mark.asyncio
async def test_firebase_verifier_accepts_subject_claim_fallback(monkeypatch):
    monkeypatch.setattr(
        "dang.chat.auth.id_token.verify_firebase_token",
        lambda *_args, **_kwargs: {"sub": "firebase-subject"},
    )
    verifier = FirebaseTokenVerifier("dang-firebase-project")

    assert await verifier.verify("signed-id-token") == "firebase-subject"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        {},
        {"uid": ""},
        {"uid": " "},
        {"uid": " firebase-user "},
        {"uid": "x" * 129},
        {"uid": 123},
        [],
    ],
)
async def test_firebase_verifier_rejects_invalid_uid_claims(monkeypatch, claims):
    monkeypatch.setattr(
        "dang.chat.auth.id_token.verify_firebase_token",
        lambda *_args, **_kwargs: claims,
    )
    verifier = FirebaseTokenVerifier("dang-firebase-project")

    with pytest.raises(ChatAuthenticationError, match="UID|claims"):
        await verifier.verify("signed-id-token")


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["", "x" * 16_385])
async def test_firebase_verifier_rejects_empty_or_oversized_tokens(token):
    verifier = FirebaseTokenVerifier("dang-firebase-project")

    with pytest.raises(ChatAuthenticationError, match="token is invalid"):
        await verifier.verify(token)


@pytest.mark.parametrize("project_id", ["", " ", " dang-project", "dang-project "])
def test_firebase_verifier_rejects_untrimmed_project_id(project_id):
    with pytest.raises(ValueError, match="project ID"):
        FirebaseTokenVerifier(project_id)


def test_firebase_verifier_requires_project_id():
    with pytest.raises(ValueError, match="project ID"):
        FirebaseTokenVerifier("")
