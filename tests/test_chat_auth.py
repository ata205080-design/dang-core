from __future__ import annotations

import pytest
from firebase_admin import auth as firebase_auth

from dang.chat.auth import (
    ChatAuthenticationError,
    ChatAuthenticationUnavailableError,
    FirebaseTokenVerifier,
)


def make_verifier(monkeypatch, verify):
    captured = {}

    def app_factory(project_id):
        captured["project_id"] = project_id
        return object()

    monkeypatch.setattr("dang.chat.auth.firebase_auth.verify_id_token", verify)
    return FirebaseTokenVerifier(
        "dang-firebase-project",
        app_factory=app_factory,
    ), captured


@pytest.mark.asyncio
async def test_firebase_verifier_checks_revocation_with_configured_project(monkeypatch):
    captured = {}

    def verify(token, *, app, check_revoked):
        captured["token"] = token
        captured["app"] = app
        captured["check_revoked"] = check_revoked
        return {"uid": "firebase-user-123"}

    verifier, app_info = make_verifier(monkeypatch, verify)

    assert await verifier.verify("signed-id-token") == "firebase-user-123"
    assert app_info["project_id"] == "dang-firebase-project"
    assert captured["token"] == "signed-id-token"
    assert captured["check_revoked"] is True
    assert captured["app"] is not None


@pytest.mark.asyncio
async def test_firebase_verifier_accepts_subject_claim_fallback(monkeypatch):
    verifier, _ = make_verifier(
        monkeypatch,
        lambda *_args, **_kwargs: {"sub": "firebase-subject"},
    )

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
    verifier, _ = make_verifier(
        monkeypatch,
        lambda *_args, **_kwargs: claims,
    )

    with pytest.raises(ChatAuthenticationError, match="UID|claims"):
        await verifier.verify("signed-id-token")


@pytest.mark.asyncio
async def test_firebase_verifier_rejects_revoked_tokens(monkeypatch):
    def verify(*_args, **_kwargs):
        raise firebase_auth.RevokedIdTokenError("revoked")

    verifier, _ = make_verifier(monkeypatch, verify)

    with pytest.raises(ChatAuthenticationError, match="revoked"):
        await verifier.verify("signed-id-token")


@pytest.mark.asyncio
async def test_firebase_verifier_fails_closed_when_revocation_check_unavailable(monkeypatch):
    def verify(*_args, **_kwargs):
        raise RuntimeError("Firebase Auth unavailable")

    verifier, _ = make_verifier(monkeypatch, verify)

    with pytest.raises(ChatAuthenticationUnavailableError, match="temporarily unavailable"):
        await verifier.verify("signed-id-token")


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["", "x" * 16_385])
async def test_firebase_verifier_rejects_empty_or_oversized_tokens(token):
    verifier = FirebaseTokenVerifier(
        "dang-firebase-project",
        app_factory=lambda _project_id: object(),
    )

    with pytest.raises(ChatAuthenticationError, match="token is invalid"):
        await verifier.verify(token)


@pytest.mark.parametrize("project_id", ["", " ", " dang-project", "dang-project "])
def test_firebase_verifier_rejects_untrimmed_project_id(project_id):
    with pytest.raises(ValueError, match="project ID"):
        FirebaseTokenVerifier(project_id)


def test_firebase_verifier_requires_project_id():
    with pytest.raises(ValueError, match="project ID"):
        FirebaseTokenVerifier("")
