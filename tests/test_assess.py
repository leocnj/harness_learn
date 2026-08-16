from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from benefits_compare.align import align_inventories
from benefits_compare.assess import assess_packets, build_packets, build_packets_with_skips
from benefits_compare.contracts import (
    AlignmentStatus,
    AssessedFinding,
    AssessmentPacket,
    BenefitFact,
    BenefitSection,
    CandidateFinding,
    ChangeType,
    DocumentArtifact,
    DocumentInventory,
    EvidenceRef,
    EvidenceStatus,
    ExtractionStatus,
    Materiality,
    PacketResult,
    PageArtifact,
    ReviewStatus,
    SectionAlignment,
    SkippedAssessmentPacket,
    TableContext,
)
from benefits_compare.diff import detect_changes
from benefits_compare.ingest import extract_pdf
from benefits_compare.inventory import build_inventory
from benefits_compare.openrouter import build_request_body

SOURCE_OLD = "a" * 64
SOURCE_NEW = "b" * 64
FIXTURE_DIR = Path(__file__).parent / "fixtures"


def test_packets_never_cross_top_level_benefit_sections() -> None:
    old, new, alignments, candidates = comparison_fixture()

    packets = build_packets(old, new, alignments, candidates)

    assert all(packet.top_level_section for packet in packets)
    assert {packet.top_level_section for packet in packets} == {"coverage", "funding"}
    assert {candidate.finding_id for packet in packets for candidate in packet.candidates} == {
        candidate.finding_id for candidate in candidates
    }
    assert all("candidate_checklist" in packet.rubric.lower() for packet in packets)
    assert all("absence-search" in packet.rubric.lower() for packet in packets)
    assert all(
        packet.response_schema["required"] == ["packet_id", "findings"] for packet in packets
    )


def test_compact_fixtures_keep_all_candidates_in_bounded_packets() -> None:
    old = build_inventory(extract_pdf(FIXTURE_DIR / "mock_old.pdf"))
    new = build_inventory(extract_pdf(FIXTURE_DIR / "mock_new.pdf"))
    alignments = tuple(align_inventories(old, new))
    candidates = tuple(detect_changes(old, new, alignments))

    result = build_packets_with_skips(
        old,
        new,
        alignments,
        candidates,
        max_serialized_chars=40_000,
    )

    packet_candidate_ids = [
        candidate.finding_id
        for packet in result.packets
        for candidate in packet.candidates
    ]
    assert len(candidates) == 98
    assert result.skipped_packets == ()
    assert len(packet_candidate_ids) == len(set(packet_candidate_ids))
    assert set(packet_candidate_ids) == {candidate.finding_id for candidate in candidates}
    assert all(len(packet.model_dump_json()) <= 40_000 for packet in result.packets)
    assert all(
        len(build_request_body(packet, "vendor/model")["messages"][1]["content"]) <= 40_000
        for packet in result.packets
    )
    for packet in result.packets:
        packet_evidence_ids = {item.evidence_id for item in packet.evidence}
        for candidate in packet.candidates:
            assert set(candidate.old_evidence_ids + candidate.new_evidence_ids) <= packet_evidence_ids


def test_evidence_only_packets_use_a_smaller_bound() -> None:
    old = build_inventory(extract_pdf(FIXTURE_DIR / "mock_old.pdf"))
    new = build_inventory(extract_pdf(FIXTURE_DIR / "mock_new.pdf"))
    alignments = tuple(align_inventories(old, new))
    candidates = tuple(detect_changes(old, new, alignments))

    result = build_packets_with_skips(
        old,
        new,
        alignments,
        candidates,
        max_serialized_chars=40_000,
        max_absence_packet_chars=12_000,
    )

    assert result.skipped_packets == ()
    assert all(
        len(build_request_body(packet, "vendor/model")["messages"][1]["content"])
        <= (12_000 if not packet.candidates else 40_000)
        for packet in result.packets
    )


def test_packet_response_schema_places_definitions_at_document_root() -> None:
    old, new, alignments, candidates = comparison_fixture()

    packet = build_packets(old, new, alignments[:1], candidates[:1])[0]
    schema = packet.response_schema

    assert "$defs" in schema
    assert "$defs" not in schema["properties"]["findings"]["items"]


def test_oversized_section_splits_on_subsection_boundary() -> None:
    old, new, alignments, candidates = oversized_medical_fixture()

    packets = build_packets(old, new, alignments, candidates, max_serialized_chars=40_000)

    assert len(packets) > 1
    assert all(len(packet.model_dump_json()) <= 40_000 for packet in packets)
    assert all(packet.top_level_section == "coverage" for packet in packets)


def test_oversized_indivisible_packet_is_skipped_and_reported() -> None:
    old, new, alignments, candidates = oversized_medical_fixture()

    result = build_packets_with_skips(
        old,
        new,
        alignments,
        candidates,
        max_serialized_chars=1_000,
    )

    assert result.packets == ()
    assert result.skipped_packets
    assert all(isinstance(skipped, SkippedAssessmentPacket) for skipped in result.skipped_packets)
    assert {skipped.top_level_section for skipped in result.skipped_packets} == {"coverage"}
    assert all(
        skipped.serialized_chars > skipped.max_serialized_chars
        and skipped.reason == "max_serialized_chars_exceeded"
        for skipped in result.skipped_packets
    )


def test_split_packet_metadata_stays_with_its_evidence_unit() -> None:
    old, new, alignments, candidates = oversized_medical_fixture()

    packets = build_packets(old, new, alignments, candidates, max_serialized_chars=40_000)

    for packet in packets:
        evidence_ids = {item.evidence_id for item in packet.evidence}
        context = packet.rubric.split("PACKET CONTEXT (JSON):", 1)[1]
        packet_context = json.loads(context)
        assert set(packet_context["evidence_dictionary"]) == evidence_ids
        for section in packet_context["structured_sections"]:
            assert set(section["evidence_ids"]) <= evidence_ids
            assert set(section["fact_ids"]) <= {
                fact["fact_id"] for fact in packet_context["structured_facts"]
            }
        for fact in packet_context["structured_facts"]:
            assert set(fact["evidence_ids"]) <= evidence_ids


def test_table_row_group_keeps_footnote_with_its_row() -> None:
    old, new, alignments, candidates = table_fixture()

    packets = build_packets(old, new, alignments, candidates, max_serialized_chars=8_000)

    assert len(packets) > 1
    for packet in packets:
        evidence_ids = {evidence.evidence_id for evidence in packet.evidence}
        for evidence in packet.evidence:
            context = evidence.table_context
            if context is None:
                continue
            if context.row_index in {1, 2}:
                assert {"old-footnote", "new-footnote"} <= evidence_ids


def test_shared_footnote_does_not_pull_unrelated_row_facts_into_packets() -> None:
    old, new, alignments, candidates = table_fixture()

    packets = build_packets(old, new, alignments, candidates, max_serialized_chars=8_000)

    row_packet_facts: dict[int, set[str]] = {}
    for packet in packets:
        row_indexes = {
            evidence.table_context.row_index
            for evidence in packet.evidence
            if evidence.table_context is not None
        }
        context = json.loads(packet.rubric.split("PACKET CONTEXT (JSON):", 1)[1])
        facts = {fact["fact_id"]: fact for fact in context["structured_facts"]}
        for row_index in row_indexes:
            row_packet_facts[row_index] = set(facts)
            assert {"old-footnote", "new-footnote"} <= {
                item.evidence_id for item in packet.evidence
            }
            expected = {
                f"old-row-{row_index}",
                f"new-row-{row_index}",
            }
            assert expected <= set(facts)
            assert set(facts) == expected
            for fact in facts.values():
                assert any(
                    evidence_id in {"old-row", "old-other", "new-row", "new-other"}
                    for evidence_id in fact["evidence_ids"]
                )

    assert row_packet_facts == {
        1: {"old-row-1", "new-row-1"},
        2: {"old-row-2", "new-row-2"},
    }


def test_malformed_response_repair_packet_is_bounded_and_keeps_context() -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments[:1], candidates[:1])
    packet = packets[0]
    initial = PacketResult(
        packet_id=packet.packet_id,
        complete=False,
        findings=(),
        error_code="malformed_inner_schema",
        session_id="session-1",
        stats={
            "validation_errors": ["findings.0.materiality: field required"],
            "raw_response": "x" * 100_001,
        },
    )
    runner = FakeRunner(
        [
            initial,
            initial.model_copy(update={"session_id": "session-2"}),
        ]
    )

    batch = assess_packets(packets, runner)

    repair_packet = runner.calls[1]
    assert len(repair_packet.model_dump_json()) <= 40_000
    assert "validation errors" in repair_packet.rubric.lower()
    assert "materiality" in repair_packet.rubric
    assert "truncat" in repair_packet.rubric.lower()
    assert repair_packet.packet_id == packet.packet_id
    assert repair_packet.candidates == packet.candidates
    assert repair_packet.evidence == packet.evidence
    assert repair_packet.response_schema == packet.response_schema
    assert batch.complete is False


def test_assessment_logs_safe_packet_progress(caplog) -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments[:1], candidates[:1])
    packet = packets[0]

    caplog.set_level("INFO", logger="benefits_compare.assess")
    assess_packets(packets, FakeRunner([complete_result(packet, ())]))

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert f"packet_id={packet.packet_id}" in messages
    assert "LLM packet started" in messages
    assert "LLM packet completed" in messages
    assert "serialized_chars=" in messages
    assert "packet content" not in messages


def test_skipped_packets_make_assessment_batch_incomplete() -> None:
    skipped = SkippedAssessmentPacket(
        packet_id="packet:coverage:oversized",
        top_level_section="coverage",
        serialized_chars=50_000,
        max_serialized_chars=40_000,
        reason="max_serialized_chars_exceeded",
    )

    batch = assess_packets((), FakeRunner([]), skipped_packets=(skipped,))

    assert batch.complete is False
    assert batch.packets == ()
    assert batch.findings == ()
    assert batch.skipped_packets == (skipped,)


def test_failed_repair_does_not_retain_raw_model_output_in_final_stats() -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments[:1], candidates[:1])
    packet = packets[0]
    initial = PacketResult(
        packet_id=packet.packet_id,
        complete=False,
        findings=(),
        error_code="malformed_inner_schema",
        session_id="session-1",
        stats={
            "validation_errors": ["initial validation error"],
            "raw_response": "initial-secret",
        },
    )
    failed_repair = PacketResult(
        packet_id=packet.packet_id,
        complete=False,
        findings=(),
        error_code="malformed_inner_schema",
        session_id="session-2",
        stats={
            "validation_errors": ["repair validation error"],
            "raw_response": "second-secret-model-output",
        },
    )

    batch = assess_packets(packets, FakeRunner([initial, failed_repair]))

    assert "raw_response" not in batch.packets[0].stats
    assert "second-secret-model-output" not in repr(batch)
    assert batch.packets[0].stats["validation_errors"] == ["repair validation error"]


def test_empty_evidence_alignment_is_retained_in_packet_coverage() -> None:
    old = inventory(
        "old.pdf",
        SOURCE_OLD,
        (section("old-empty", "Medical Benefits", "coverage", 1, ()),),
        (),
    )
    new = inventory(
        "new.pdf",
        SOURCE_NEW,
        (section("new-empty", "Medical Benefits", "coverage", 1, ()),),
        (),
    )

    packets = build_packets(
        old,
        new,
        (alignment("a-empty", "old-empty", "new-empty", ("medical",)),),
        (),
    )

    assert [packet.alignment_ids for packet in packets] == [("a-empty",)]


def test_aligned_sections_are_not_coalesced_into_one_packet() -> None:
    old, new, alignments, candidates = comparison_fixture()
    old = old.model_copy(
        update={
            "sections": tuple(
                section.model_copy(update={"category": "coverage"}) for section in old.sections
            )
        }
    )
    new = new.model_copy(
        update={
            "sections": tuple(
                section.model_copy(update={"category": "coverage"}) for section in new.sections
            )
        }
    )
    candidates = tuple(
        candidate.model_copy(update={"benefit_category": "coverage"}) for candidate in candidates
    )

    packets = build_packets(old, new, alignments, candidates)

    assert [packet.alignment_ids for packet in packets] == [("a-medical",), ("a-fsa",)]


def test_candidate_ordering_is_stable() -> None:
    old, new, alignments, candidates = comparison_fixture()

    first = build_packets(old, new, alignments, candidates)
    second = build_packets(old, new, tuple(reversed(alignments)), tuple(reversed(candidates)))

    assert [packet.model_dump_json() for packet in first] == [
        packet.model_dump_json() for packet in second
    ]


def test_omitted_deterministic_candidate_is_retained() -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments, candidates)
    runner = FakeRunner([complete_result(packet, ()) for packet in packets])

    batch = assess_packets(packets, runner)

    assert batch.complete is True
    assert {finding.finding_id for finding in batch.findings} == {
        candidate.finding_id for candidate in candidates
    }
    retained = next(
        finding for finding in batch.findings if finding.finding_id == "finding-medical"
    )
    assert retained.detector_sources == ("fact-diff",)
    assert retained.model_packet_ids == ()


def test_invalid_inner_schema_gets_one_repair_attempt() -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments[:1], candidates[:1])
    packet = packets[0]
    repaired_finding = assessed(candidates[0], packet.packet_id)
    runner = FakeRunner(
        [
            PacketResult(
                packet_id=packet.packet_id,
                complete=False,
                findings=(),
                error_code="malformed_inner_schema",
                session_id="session-1",
                stats={
                    "validation_errors": ["findings.0.materiality: field required"],
                    "raw_response": '{"packet_id":"bad","findings":[{"oops":true]}',
                },
            ),
            PacketResult(
                packet_id=packet.packet_id,
                complete=True,
                findings=(repaired_finding,),
                error_code=None,
                session_id="session-2",
                stats={},
            ),
        ]
    )

    batch = assess_packets(packets, runner)

    assert len(runner.calls) == 2
    repair_packet = runner.calls[1]
    assert repair_packet.packet_id == packet.packet_id
    assert "validation errors" in repair_packet.rubric.lower()
    assert "materiality" in repair_packet.rubric
    assert "oops" in repair_packet.rubric
    assert repair_packet.candidates == packet.candidates
    assert repair_packet.evidence == packet.evidence
    assert batch.complete is True
    assert batch.packets[0].packet_id == packet.packet_id
    assert batch.findings[0].model_packet_ids == (packet.packet_id,)
    assert batch.packets[0].warnings == ("schema_repair_attempted",)


@pytest.mark.parametrize("error_code", ["openrouter_malformed_response", "openrouter_schema_invalid"])
def test_openrouter_output_failures_get_one_repair_attempt(error_code: str) -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments[:1], candidates[:1])
    packet = packets[0]
    repaired_finding = assessed(candidates[0], packet.packet_id)
    initial = PacketResult(
        packet_id=packet.packet_id,
        complete=False,
        findings=(),
        error_code=error_code,
        session_id="session-1",
        stats={},
    )
    repaired = PacketResult(
        packet_id=packet.packet_id,
        complete=True,
        findings=(repaired_finding,),
        error_code=None,
        session_id="session-2",
        stats={},
    )

    runner = FakeRunner([initial, repaired])
    batch = assess_packets(packets, runner)

    assert len(runner.calls) == 2
    assert "validation errors" in runner.calls[1].rubric.lower()
    assert error_code in runner.calls[1].rubric
    assert batch.complete is True
    assert batch.packets[0].warnings == ("schema_repair_attempted",)


def test_repeated_invalid_schema_marks_packet_incomplete_after_one_repair() -> None:
    old, new, alignments, candidates = comparison_fixture()
    packets = build_packets(old, new, alignments[:1], candidates[:1])
    packet = packets[0]
    invalid = PacketResult(
        packet_id=packet.packet_id,
        complete=False,
        findings=(),
        error_code="malformed_inner_schema",
        session_id="session-1",
        stats={},
    )
    runner = FakeRunner(
        [
            invalid,
            invalid.model_copy(update={"packet_id": packet.packet_id, "session_id": "session-2"}),
        ]
    )

    batch = assess_packets(packets, runner)

    assert len(runner.calls) == 2
    assert batch.complete is False
    assert batch.packets[0].complete is False
    assert batch.packets[0].error_code == "malformed_inner_schema"
    assert {finding.finding_id for finding in batch.findings} == {candidates[0].finding_id}


def comparison_fixture() -> tuple[
    DocumentInventory,
    DocumentInventory,
    tuple[SectionAlignment, ...],
    tuple[CandidateFinding, ...],
]:
    old_sections = (
        section("old-medical", "Medical Benefits", "coverage", 2, ("old-medical-value",)),
        section("old-fsa", "Healthcare FSA", "funding", 4, ("old-fsa-value",)),
    )
    new_sections = (
        section("new-medical", "Medical Benefits", "coverage", 3, ("new-medical-value",)),
        section("new-fsa", "Healthcare FSA", "funding", 5, ("new-fsa-value",)),
    )
    old = inventory("old.pdf", SOURCE_OLD, old_sections, ("old-medical-value", "old-fsa-value"))
    new = inventory("new.pdf", SOURCE_NEW, new_sections, ("new-medical-value", "new-fsa-value"))
    alignments = (
        alignment("a-medical", "old-medical", "new-medical", ("medical",)),
        alignment("a-fsa", "old-fsa", "new-fsa", ("fsa",)),
    )
    candidates = (
        candidate(
            "finding-medical",
            "coverage",
            "old-medical-value",
            "new-medical-value",
            ("old-medical-value",),
            ("new-medical-value",),
        ),
        candidate(
            "finding-fsa",
            "funding",
            "old-fsa-value",
            "new-fsa-value",
            ("old-fsa-value",),
            ("new-fsa-value",),
        ),
    )
    return old, new, alignments, candidates


def oversized_medical_fixture() -> tuple[
    DocumentInventory,
    DocumentInventory,
    tuple[SectionAlignment, ...],
    tuple[CandidateFinding, ...],
]:
    old_evidence = tuple(
        evidence(
            f"old-{index}",
            SOURCE_OLD,
            f"Old evidence {index} " + "x" * 1_000,
            1,
            table_id="medical",
            row_index=index + 1,
        )
        for index in range(35)
    )
    new_evidence = tuple(
        evidence(
            f"new-{index}",
            SOURCE_NEW,
            f"New evidence {index} " + "y" * 1_000,
            1,
            table_id="medical",
            row_index=index + 1,
        )
        for index in range(35)
    )
    old_section = section(
        "old-medical",
        "Medical Benefits",
        "coverage",
        1,
        tuple(item.evidence_id for item in old_evidence),
    )
    new_section = section(
        "new-medical",
        "Medical Benefits",
        "coverage",
        1,
        tuple(item.evidence_id for item in new_evidence),
    )
    old = inventory("old.pdf", SOURCE_OLD, (old_section,), (), old_evidence)
    new = inventory("new.pdf", SOURCE_NEW, (new_section,), (), new_evidence)
    return old, new, (alignment("a-medical", "old-medical", "new-medical", ("medical",)),), ()


def table_fixture() -> tuple[
    DocumentInventory,
    DocumentInventory,
    tuple[SectionAlignment, ...],
    tuple[CandidateFinding, ...],
]:
    old_evidence = (
        evidence("old-row", SOURCE_OLD, "$500 [1]", 1, table_id="medical", row_index=1),
        evidence("old-footnote", SOURCE_OLD, "1 Shared qualifier", 1),
        evidence("old-other", SOURCE_OLD, "$1,000 [1]", 1, table_id="medical", row_index=2),
    )
    new_evidence = (
        evidence("new-row", SOURCE_NEW, "$600 [1]", 1, table_id="medical", row_index=1),
        evidence("new-footnote", SOURCE_NEW, "1 Shared qualifier", 1),
        evidence("new-other", SOURCE_NEW, "$1,200 [1]", 1, table_id="medical", row_index=2),
    )
    old_section = section(
        "old-medical",
        "Medical Benefits",
        "coverage",
        1,
        tuple(item.evidence_id for item in old_evidence),
    )
    new_section = section(
        "new-medical",
        "Medical Benefits",
        "coverage",
        1,
        tuple(item.evidence_id for item in new_evidence),
    )
    old_facts = tuple(
        BenefitFact(
            fact_id=f"old-row-{row_index}",
            section_id="old-medical",
            label=f"Row {row_index}",
            raw_value=value,
            normalized_value=value,
            value_type="currency",
            context=f"row={row_index}",
            evidence_ids=(row_evidence_id, "old-footnote"),
        )
        for row_index, (row_evidence_id, value) in enumerate(
            (("old-row", "$500"), ("old-other", "$1,000")),
            start=1,
        )
    )
    new_facts = tuple(
        BenefitFact(
            fact_id=f"new-row-{row_index}",
            section_id="new-medical",
            label=f"Row {row_index}",
            raw_value=value,
            normalized_value=value,
            value_type="currency",
            context=f"row={row_index}",
            evidence_ids=(row_evidence_id, "new-footnote"),
        )
        for row_index, (row_evidence_id, value) in enumerate(
            (("new-row", "$600"), ("new-other", "$1,200")),
            start=1,
        )
    )
    old = inventory("old.pdf", SOURCE_OLD, (old_section,), (), old_evidence, old_facts)
    new = inventory("new.pdf", SOURCE_NEW, (new_section,), (), new_evidence, new_facts)
    row_candidate = candidate("finding-row", "coverage", "$500", "$600", ("old-row",), ("new-row",))
    return (
        old,
        new,
        (alignment("a-medical", "old-medical", "new-medical", ("medical",)),),
        (row_candidate,),
    )


def section(
    section_id: str,
    heading: str,
    category: str,
    page: int,
    evidence_ids: tuple[str, ...],
) -> BenefitSection:
    return BenefitSection(
        section_id=section_id,
        heading=heading,
        category=category,
        parent_heading=None,
        page_start=page,
        page_end=page,
        fact_ids=(),
        evidence_ids=evidence_ids,
    )


def inventory(
    filename: str,
    source_sha: str,
    sections: tuple[BenefitSection, ...],
    fact_labels: tuple[str, ...],
    extra_evidence: tuple[EvidenceRef, ...] = (),
    facts_override: tuple[BenefitFact, ...] | None = None,
) -> DocumentInventory:
    facts = (
        facts_override
        if facts_override is not None
        else tuple(
            BenefitFact(
                fact_id=f"{filename}:{index}",
                section_id=sections[0].section_id,
                label=label,
                raw_value=label,
                normalized_value=label.lower(),
                value_type="text",
                context=f"section={sections[0].section_id}",
                evidence_ids=(),
            )
            for index, label in enumerate(fact_labels)
        )
    )
    max_page = max(section.page_end for section in sections)
    pages = tuple(
        PageArtifact(
            pdf_page=page,
            printed_page=None,
            blocks=(),
            tables=(),
            extraction_status=ExtractionStatus.TEXT,
        )
        for page in range(1, max_page + 1)
    )
    document = DocumentArtifact(
        source_path=f"/tmp/{filename}",
        source_filename=filename,
        source_sha256=source_sha,
        page_count=max_page,
        pages=pages,
        complete=True,
    )
    section_fact_ids = tuple(
        section.model_copy(
            update={
                "fact_ids": tuple(
                    fact.fact_id for fact in facts if fact.section_id == section.section_id
                )
            }
        )
        for section in sections
    )
    section_evidence = tuple(
        evidence(item, source_sha, item, section.page_start)
        for section in section_fact_ids
        for item in section.evidence_ids
        if not any(existing.evidence_id == item for existing in extra_evidence)
    )
    merged_evidence = tuple(
        {item.evidence_id: item for item in (*section_evidence, *extra_evidence)}.values()
    )
    return DocumentInventory(
        document=document,
        sections=section_fact_ids,
        facts=facts,
        evidence=merged_evidence,
    )


def evidence(
    evidence_id: str,
    source_sha: str,
    excerpt: str,
    page: int,
    *,
    table_id: str | None = None,
    row_index: int = 0,
) -> EvidenceRef:
    context = (
        TableContext(
            table_id=table_id,
            row_index=row_index,
            column_index=1,
            row_labels=("Employee Only",),
            column_labels=("In-Network",),
        )
        if table_id is not None
        else None
    )
    return EvidenceRef(
        evidence_id=evidence_id,
        source_filename="old.pdf" if source_sha == SOURCE_OLD else "new.pdf",
        source_sha256=source_sha,
        pdf_page=page,
        printed_page=None,
        section_path=("Medical Benefits",),
        excerpt=excerpt,
        extraction_method="test",
        table_context=context,
    )


def alignment(
    alignment_id: str,
    old_section_id: str,
    new_section_id: str,
    terms: tuple[str, ...],
) -> SectionAlignment:
    return SectionAlignment(
        alignment_id=alignment_id,
        old_section_id=old_section_id,
        new_section_id=new_section_id,
        score=1.0,
        status=AlignmentStatus.MATCHED,
        signals=("heading",),
        absence_search_terms=terms,
    )


def candidate(
    finding_id: str,
    category: str,
    old_value: str | None,
    new_value: str | None,
    old_evidence_ids: tuple[str, ...],
    new_evidence_ids: tuple[str, ...],
) -> CandidateFinding:
    return CandidateFinding(
        finding_id=finding_id,
        benefit_category=category,
        change_type=ChangeType.NUMERIC_CHANGED,
        old_value=old_value,
        new_value=new_value,
        old_evidence_ids=old_evidence_ids,
        new_evidence_ids=new_evidence_ids,
        affected_population="employee only",
        detector_sources=("fact-diff",),
    )


def assessed(candidate: CandidateFinding, packet_id: str) -> AssessedFinding:
    return AssessedFinding(
        **candidate.model_dump(),
        materiality=Materiality.HIGH,
        broker_impact="Review changed benefit amount.",
        confidence=0.8,
        evidence_status=EvidenceStatus.COMPLETE,
        review_status=ReviewStatus.PROVISIONAL_MACHINE_ASSISTED,
        model_packet_ids=(packet_id,),
    )


def complete_result(
    packet: AssessmentPacket, findings: tuple[AssessedFinding, ...]
) -> PacketResult:
    return PacketResult(
        packet_id=packet.packet_id,
        complete=True,
        findings=findings,
        error_code=None,
        session_id=f"session-{packet.packet_id}",
        stats={},
    )


@dataclass
class FakeRunner:
    results: list[PacketResult]

    def __post_init__(self) -> None:
        self.calls: list[AssessmentPacket] = []

    def run(self, packet: AssessmentPacket) -> PacketResult:
        self.calls.append(packet)
        return self.results.pop(0)
