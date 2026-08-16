from __future__ import annotations

from benefits_compare.assessment_result import packet_result_from_payload
from benefits_compare.contracts import AssessmentPacket


def packet(packet_id: str = "p1") -> AssessmentPacket:
    return AssessmentPacket(
        packet_id=packet_id,
        top_level_section="medical",
        alignment_ids=("a1",),
        candidates=(),
        evidence=(),
        rubric="classify material changes",
        response_schema={"type": "object"},
    )


def test_packet_result_from_payload_validates_findings() -> None:
    result = packet_result_from_payload(
        {"packet_id": "p1", "findings": []},
        packet("p1"),
        session_id="conversation-1",
        warnings=("runner_warning",),
        stats={"usage": {"total_tokens": 3}},
    )

    assert result.complete is True
    assert result.session_id == "conversation-1"
    assert result.warnings == ("runner_warning",)
    assert result.stats["usage"]["total_tokens"] == 3


def test_packet_result_from_payload_rejects_packet_id_mismatch() -> None:
    result = packet_result_from_payload(
        {"packet_id": "other", "findings": []},
        packet("p1"),
        session_id="conversation-1",
    )

    assert result.complete is False
    assert result.error_code == "packet_id_mismatch"
    assert result.findings == ()


def test_packet_result_from_payload_rejects_missing_findings() -> None:
    result = packet_result_from_payload(
        {"packet_id": "p1"},
        packet("p1"),
        session_id="conversation-1",
    )

    assert result.complete is False
    assert result.error_code == "malformed_inner_schema"
    assert result.stats["validation_errors"]


def test_packet_result_from_payload_rejects_invalid_finding_schema() -> None:
    result = packet_result_from_payload(
        {"packet_id": "p1", "findings": [{"finding_id": "missing-fields"}]},
        packet("p1"),
        session_id="conversation-1",
    )

    assert result.complete is False
    assert result.error_code == "malformed_inner_schema"
    assert result.stats["validation_errors"]
    assert "raw_response" in result.stats
