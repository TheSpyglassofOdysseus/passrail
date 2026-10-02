"""Short-lived execution capabilities minted from a live Passrail claim."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
from typing import Any

GRANT_SCHEMA = "passrail-execution-grant-v1"
GRANT_AUDIENCE = "bridger-local-execution"
RISK_CLASSES = {"SAFE_RETRY", "NO_AUTO_RETRY"}
MAX_REQUEST_BYTES = 240 * 1024
MAX_TTL_SECONDS = 300


class GrantError(ValueError):
    pass


def canonical(value: Any) -> str:
    def validate(obj: Any) -> None:
        if obj is None or type(obj) in (str, bool, int):
            return
        if type(obj) is float and math.isfinite(obj):
            return
        if type(obj) is list:
            for child in obj:
                validate(child)
            return
        if type(obj) is dict and all(type(key) is str for key in obj):
            for child in obj.values():
                validate(child)
            return
        raise GrantError("value must be finite, standard JSON")
    validate(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def request(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise GrantError("execution request must be an object")
    required = {"execution_id", "tool", "arguments", "requested_risk_class"}
    if set(value) != required:
        raise GrantError("execution request fields are invalid")
    execution_id = value["execution_id"]
    tool = value["tool"]
    arguments = value["arguments"]
    risk_class = value["requested_risk_class"]
    if not isinstance(execution_id, str) or not execution_id or len(execution_id) > 128:
        raise GrantError("invalid execution_id")
    if not all(ch.isalnum() or ch in "._:-" for ch in execution_id):
        raise GrantError("invalid execution_id")
    if not isinstance(tool, str) or not tool or len(tool) > 256:
        raise GrantError("invalid tool")
    if not isinstance(arguments, dict):
        raise GrantError("arguments must be an object")
    if risk_class not in RISK_CLASSES:
        raise GrantError("invalid requested_risk_class")
    encoded = canonical(value).encode("utf-8")
    if len(encoded) > MAX_REQUEST_BYTES:
        raise GrantError("execution request exceeds grant limit")
    return dict(value)


def request_sha256(value: Any) -> str:
    return hashlib.sha256(canonical(request(value)).encode("utf-8")).hexdigest()


def validate_signing_key(key: bytes) -> bytes:
    if not isinstance(key, bytes) or len(key) < 32:
        raise GrantError("signing key must contain at least 32 bytes")
    return key


def sign(payload: dict[str, Any], key: bytes) -> str:
    validate_signing_key(key)
    return hmac.new(key, canonical(payload).encode("utf-8"), hashlib.sha256).hexdigest()


def signed_grant(
    *,
    item_id: int,
    project: str,
    message_key: str,
    envelope_hash: str,
    attempt: int,
    execution_request: dict[str, Any],
    issued_at: float,
    expires_at: float,
    key: bytes,
    audience: str = GRANT_AUDIENCE,
) -> dict[str, Any]:
    req = request(execution_request)
    if type(item_id) is not int or item_id <= 0:
        raise GrantError("invalid item_id")
    if type(attempt) is not int or attempt <= 0:
        raise GrantError("invalid attempt")
    if not isinstance(project, str) or not project:
        raise GrantError("invalid project")
    if not isinstance(message_key, str) or not message_key:
        raise GrantError("invalid message_key")
    if not isinstance(envelope_hash, str) or len(envelope_hash) != 64:
        raise GrantError("invalid envelope_hash")
    if not isinstance(audience, str) or not audience:
        raise GrantError("invalid audience")
    for name, value in (("issued_at", issued_at), ("expires_at", expires_at)):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise GrantError(f"invalid {name}")
    if expires_at <= issued_at:
        raise GrantError("grant expiry must be after issue time")
    payload = {
        "schema_version": GRANT_SCHEMA,
        "audience": audience,
        "item_id": item_id,
        "project": project,
        "message_key": message_key,
        "envelope_hash": envelope_hash,
        "attempt": attempt,
        "execution_id": req["execution_id"],
        "tool": req["tool"],
        "request_sha256": request_sha256(req),
        "requested_risk_class": req["requested_risk_class"],
        "issued_at": issued_at,
        "expires_at": expires_at,
        "nonce": secrets.token_hex(16),
    }
    return {"grant": payload, "signature": sign(payload, key)}
