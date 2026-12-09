"""Authenticated encryption for minimized, schema-validated workflow JSON."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
from collections.abc import Mapping
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


MAX_CONTEXT_BYTES = 16_384
_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
_MAX_ENVELOPE = 22_100


class WorkflowContextError(ValueError):
    """Fixed-message failure; never exposes context or key material."""


def _check_json(value: Any, *, depth: int = 0, budget: list[int]) -> None:
    budget[0] -= 1
    if budget[0] < 0 or depth > 16:
        raise WorkflowContextError("WORKFLOW_CONTEXT_BOUNDS")
    if type(value) is dict:
        if len(value) > 256:
            raise WorkflowContextError("WORKFLOW_CONTEXT_BOUNDS")
        for key, child in value.items():
            if type(key) is not str or len(key) > 256:
                raise WorkflowContextError("WORKFLOW_CONTEXT_INVALID")
            _check_json(child, depth=depth + 1, budget=budget)
    elif type(value) is list:
        if len(value) > 256:
            raise WorkflowContextError("WORKFLOW_CONTEXT_BOUNDS")
        for child in value:
            _check_json(child, depth=depth + 1, budget=budget)
    elif type(value) is str:
        if len(value) > MAX_CONTEXT_BYTES:
            raise WorkflowContextError("WORKFLOW_CONTEXT_BOUNDS")
    elif type(value) is float:
        if not math.isfinite(value):
            raise WorkflowContextError("WORKFLOW_CONTEXT_INVALID")
    elif type(value) is int:
        if value.bit_length() > 63:
            raise WorkflowContextError("WORKFLOW_CONTEXT_BOUNDS")
    elif value is not None and type(value) is not bool:
        raise WorkflowContextError("WORKFLOW_CONTEXT_INVALID")


def _encode(data: dict[str, Any]) -> bytes:
    if type(data) is not dict:
        raise WorkflowContextError("WORKFLOW_CONTEXT_OBJECT_REQUIRED")
    _check_json(data, budget=[2_048])
    try:
        payload = json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (UnicodeError, ValueError, TypeError):
        raise WorkflowContextError("WORKFLOW_CONTEXT_INVALID") from None
    if len(payload) > MAX_CONTEXT_BYTES:
        raise WorkflowContextError("WORKFLOW_CONTEXT_BOUNDS")
    return payload


def _aad(scope: tuple[str, ...]) -> bytes:
    # Canonical, unambiguous binding; only trusted, server-generated identifiers are supplied.
    return json.dumps(scope, ensure_ascii=True, separators=(",", ":")).encode("ascii")


class WorkflowContextCodec:
    """AES-GCM key ring and separate stable HMAC commitment key.

    Only explicitly selected workflow data belongs here. Tokens, credentials, raw tool responses
    and complete webhook bodies must remain outside the workflow context contract.
    """

    def __init__(
        self, *, active_key_id: str, keys: Mapping[str, bytes], commitment_key: bytes
    ) -> None:
        if (
            active_key_id not in keys or type(commitment_key) is not bytes
            or len(commitment_key) != 32 or not 1 <= len(keys) <= 16
            or any(
                type(k) is not str or not _KEY_ID.fullmatch(k) or type(v) is not bytes
                or len(v) != 32 or hmac.compare_digest(v, commitment_key) for k, v in keys.items()
            )
        ):
            raise WorkflowContextError("WORKFLOW_CONTEXT_KEY_CONFIGURATION_INVALID")
        self._active_key_id = active_key_id
        self._keys = {name: AESGCM(key) for name, key in keys.items()}
        self._commitment_key = commitment_key

    def _commitment(self, binding: bytes, payload: bytes) -> str:
        return hmac.new(
            self._commitment_key, b"dang.workflow.context.v1\0" + binding + b"\0" + payload,
            hashlib.sha256,
        ).hexdigest()

    def seal(self, data: dict[str, Any], *, scope: tuple[str, ...]) -> tuple[str, str]:
        payload = _encode(data)
        binding = _aad(scope)
        commitment = self._commitment(binding, payload)
        nonce = os.urandom(12)
        sealed = self._keys[self._active_key_id].encrypt(
            nonce, payload, _aad(("v1", self._active_key_id, commitment, *scope))
        )
        envelope = base64.urlsafe_b64encode(nonce + sealed).decode("ascii").rstrip("=")
        return commitment, f"v1.{self._active_key_id}.{envelope}"

    def open(
        self, envelope: str, *, commitment: str, scope: tuple[str, ...]
    ) -> dict[str, Any]:
        try:
            if (
                type(envelope) is not str or len(envelope) > _MAX_ENVELOPE
                or type(commitment) is not str or not re.fullmatch(r"[a-f0-9]{64}", commitment)
            ):
                raise ValueError
            version, key_id, token = envelope.split(".")
            if version != "v1" or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
                raise ValueError
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != token:
                raise ValueError
            if not 30 <= len(raw) <= 28 + MAX_CONTEXT_BYTES:
                raise ValueError
            payload = self._keys[key_id].decrypt(
                raw[:12], raw[12:], _aad((version, key_id, commitment, *scope))
            )
            if not hmac.compare_digest(commitment, self._commitment(_aad(scope), payload)):
                raise ValueError
            data = json.loads(payload)
            if _encode(data) != payload:
                raise ValueError
            return data
        except (ValueError, KeyError, TypeError, InvalidTag, RecursionError):
            raise WorkflowContextError("WORKFLOW_CONTEXT_UNAVAILABLE") from None
