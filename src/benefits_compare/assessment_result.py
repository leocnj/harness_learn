from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from benefits_compare.contracts import AssessedFinding, AssessmentPacket, PacketResult


def packet_result_from_payload(
    payload: object,
    packet: AssessmentPacket,
    *,
    session_id: str | None = None,
    warnings: tuple[str, ...] = (),
    stats: dict[str, Any] | None = None,
    raw_response: str | None = None,
) -> PacketResult:
    """Validate a provider-independent assessment payload."""

    if not isinstance(payload, dict):
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_json",
            warnings=warnings,
            session_id=session_id,
            stats=stats,
        )
    if payload.get("packet_id") != packet.packet_id:
        return _packet_failure(
            packet.packet_id,
            "packet_id_mismatch",
            warnings=warnings,
            session_id=session_id,
            stats=stats,
        )
    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_schema",
            warnings=warnings,
            session_id=session_id,
            stats=_schema_failure_stats(
                stats,
                raw_response or json.dumps(payload, default=str),
                [{"loc": ["findings"], "msg": "Expected a JSON array.", "type": "list_type"}],
            ),
        )
    try:
        findings = tuple(AssessedFinding.model_validate(item) for item in raw_findings)
    except ValidationError as exc:
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_schema",
            warnings=warnings,
            session_id=session_id,
            stats=_schema_failure_stats(
                stats,
                raw_response or json.dumps(payload, default=str),
                _normalized_validation_errors(exc),
            ),
        )
    except (TypeError, ValueError) as exc:
        return _packet_failure(
            packet.packet_id,
            "malformed_inner_schema",
            warnings=warnings,
            session_id=session_id,
            stats=_schema_failure_stats(
                stats,
                raw_response or json.dumps(payload, default=str),
                [
                    {
                        "loc": ["findings"],
                        "msg": str(exc) or "Invalid finding.",
                        "type": "value_error",
                    }
                ],
            ),
        )
    return PacketResult(
        packet_id=packet.packet_id,
        complete=True,
        findings=findings,
        error_code=None,
        warnings=warnings,
        session_id=session_id,
        stats={} if stats is None else stats,
    )


def _packet_failure(
    packet_id: str,
    error_code: str,
    *,
    warnings: tuple[str, ...] = (),
    session_id: str | None = None,
    stats: dict[str, Any] | None = None,
) -> PacketResult:
    return PacketResult(
        packet_id=packet_id,
        complete=False,
        findings=(),
        error_code=error_code,
        warnings=warnings,
        session_id=session_id,
        stats={} if stats is None else stats,
    )


def _schema_failure_stats(
    stats: Mapping[str, Any] | None,
    raw_response: str,
    validation_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    normalized = dict(stats) if isinstance(stats, Mapping) else {}
    normalized["validation_errors"] = validation_errors
    normalized["raw_response"] = raw_response
    return normalized


def _normalized_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    return json.loads(json.dumps(exc.errors(), default=str))
