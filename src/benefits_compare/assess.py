from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol

from benefits_compare.contracts import (
    AssessedFinding,
    AssessmentBatch,
    AssessmentPacket,
    BenefitFact,
    BenefitSection,
    CandidateFinding,
    DocumentInventory,
    EvidenceRef,
    EvidenceStatus,
    PacketResult,
    ReviewStatus,
    SectionAlignment,
    SkippedAssessmentPacket,
)
from benefits_compare.packet_json import safe_packet_json
from benefits_compare.rubric import baseline_materiality
from benefits_compare.settings import DEFAULT_MAX_ABSENCE_PACKET_CHARS, DEFAULT_MAX_PACKET_CHARS

DEFAULT_MAX_SERIALIZED_CHARS = DEFAULT_MAX_PACKET_CHARS
DEFAULT_MAX_ABSENCE_SERIALIZED_CHARS = DEFAULT_MAX_ABSENCE_PACKET_CHARS
RESOURCE_DIR = Path(__file__).with_name("resources")
ASSESS_PROMPT = (RESOURCE_DIR / "assess.md").read_text(encoding="utf-8")
REPAIR_PROMPT = (RESOURCE_DIR / "repair.md").read_text(encoding="utf-8")
_FOOTNOTE_PATTERN = re.compile(r"^\s*(\d+)[.)]?\s+")
_REPAIR_TRUNCATION_MARKER = "[RAW_RESPONSE_TRUNCATED_TO_PACKET_LIMIT]"
LOGGER = logging.getLogger(__name__)


class AssessmentRunner(Protocol):
    def run(self, packet: AssessmentPacket) -> PacketResult:
        """Run one packet through the already-preflighted LLM runner."""


@dataclass(frozen=True)
class _PacketUnit:
    top_level_section: str
    alignment_ids: tuple[str, ...]
    candidates: tuple[CandidateFinding, ...]
    evidence: tuple[EvidenceRef, ...]
    facts: tuple[tuple[str, BenefitFact], ...]
    sections: tuple[tuple[str, BenefitSection], ...]
    alignments: tuple[SectionAlignment, ...]
    unit_key: tuple[str, ...]


@dataclass(frozen=True)
class PacketBuildResult:
    packets: tuple[AssessmentPacket, ...]
    skipped_packets: tuple[SkippedAssessmentPacket, ...] = ()


@dataclass(frozen=True)
class _AlignmentData:
    alignment: SectionAlignment
    top_level_section: str
    old_sections: tuple[BenefitSection, ...]
    new_sections: tuple[BenefitSection, ...]
    old_facts: tuple[BenefitFact, ...]
    new_facts: tuple[BenefitFact, ...]
    evidence: tuple[EvidenceRef, ...]
    candidates: tuple[CandidateFinding, ...]


def build_packets(
    old: DocumentInventory,
    new: DocumentInventory,
    alignments: Sequence[SectionAlignment],
    candidates: Sequence[CandidateFinding],
    *,
    max_serialized_chars: int = DEFAULT_MAX_SERIALIZED_CHARS,
    max_absence_packet_chars: int = DEFAULT_MAX_ABSENCE_SERIALIZED_CHARS,
) -> list[AssessmentPacket]:
    """Build deterministic, top-level-bounded assessment packets.

    ``BenefitSection.category`` is the inventory's stable top-level benefit
    boundary. An alignment is kept atomic where possible; an oversized
    alignment is split only at table-row or evidence-group boundaries.
    """

    return list(
        _build_packets(
            old,
            new,
            alignments,
            candidates,
            max_serialized_chars=max_serialized_chars,
            max_absence_packet_chars=max_absence_packet_chars,
            skip_oversized=False,
        ).packets
    )


def build_packets_with_skips(
    old: DocumentInventory,
    new: DocumentInventory,
    alignments: Sequence[SectionAlignment],
    candidates: Sequence[CandidateFinding],
    *,
    max_serialized_chars: int = DEFAULT_MAX_SERIALIZED_CHARS,
    max_absence_packet_chars: int = DEFAULT_MAX_ABSENCE_SERIALIZED_CHARS,
) -> PacketBuildResult:
    """Build packets and report indivisible oversized units as skipped."""

    return _build_packets(
        old,
        new,
        alignments,
        candidates,
        max_serialized_chars=max_serialized_chars,
        max_absence_packet_chars=max_absence_packet_chars,
        skip_oversized=True,
    )


def _build_packets(
    old: DocumentInventory,
    new: DocumentInventory,
    alignments: Sequence[SectionAlignment],
    candidates: Sequence[CandidateFinding],
    *,
    max_serialized_chars: int,
    max_absence_packet_chars: int,
    skip_oversized: bool,
) -> PacketBuildResult:
    if max_serialized_chars <= 0:
        raise ValueError("max_serialized_chars must be positive")
    if max_absence_packet_chars <= 0:
        raise ValueError("max_absence_packet_chars must be positive")
    max_absence_packet_chars = min(max_absence_packet_chars, max_serialized_chars)

    old_sections = {section.section_id: section for section in old.sections}
    new_sections = {section.section_id: section for section in new.sections}
    old_evidence = _evidence_by_id(old.evidence)
    new_evidence = _evidence_by_id(new.evidence)
    old_facts = _facts_by_section(old)
    new_facts = _facts_by_section(new)
    ordered_alignments = sorted(
        alignments,
        key=lambda alignment: _alignment_sort_key(
            alignment,
            old_sections.get(alignment.old_section_id or ""),
            new_sections.get(alignment.new_section_id or ""),
        ),
    )

    assignments = _assign_candidates(
        candidates,
        ordered_alignments,
        old_sections,
        new_sections,
        old_facts,
        new_facts,
        old_evidence,
        new_evidence,
    )
    data_by_alignment: list[_AlignmentData] = []
    for alignment in ordered_alignments:
        old_section = old_sections.get(alignment.old_section_id or "")
        new_section = new_sections.get(alignment.new_section_id or "")
        sections = tuple(section for section in (old_section, new_section) if section is not None)
        if not sections:
            continue
        top_level = _top_level_section(sections[0])
        data_by_alignment.append(
            _AlignmentData(
                alignment=alignment,
                top_level_section=top_level,
                old_sections=(old_section,) if old_section is not None else (),
                new_sections=(new_section,) if new_section is not None else (),
                old_facts=tuple(
                    fact
                    for section in (old_section,)
                    if section is not None
                    for fact in old_facts.get(section.section_id, ())
                ),
                new_facts=tuple(
                    fact
                    for section in (new_section,)
                    if section is not None
                    for fact in new_facts.get(section.section_id, ())
                ),
                evidence=_alignment_evidence(
                    old_section,
                    new_section,
                    old_facts,
                    new_facts,
                    old_evidence,
                    new_evidence,
                    assignments.get(alignment.alignment_id, ()),
                ),
                candidates=tuple(assignments.get(alignment.alignment_id, ())),
            )
        )

    built_alignment_ids = {data.alignment.alignment_id for data in data_by_alignment}
    unassigned = tuple(
        [*assignments.get(None, ())]
        + [
            candidate
            for alignment_id, group in assignments.items()
            if alignment_id is not None and alignment_id not in built_alignment_ids
            for candidate in group
        ]
    )
    unassigned_units: list[_PacketUnit] = []
    if unassigned:
        grouped_unassigned: dict[str, list[CandidateFinding]] = {}
        for candidate in unassigned:
            grouped_unassigned.setdefault(candidate.benefit_category, []).append(candidate)
        for top_level, group in sorted(grouped_unassigned.items()):
            unassigned_units.append(
                _PacketUnit(
                    top_level_section=top_level,
                    alignment_ids=(),
                    candidates=tuple(sorted(group, key=lambda item: item.finding_id)),
                    evidence=(),
                    facts=(),
                    sections=(),
                    alignments=(),
                    unit_key=(top_level, "unassigned"),
                )
            )

    packets: list[AssessmentPacket] = []
    skipped_packets: list[SkippedAssessmentPacket] = []
    top_levels = sorted(
        {data.top_level_section for data in data_by_alignment}
        | {unit.top_level_section for unit in unassigned_units}
    )
    for top_level in top_levels:
        for data in data_by_alignment:
            if data.top_level_section == top_level:
                packed = _pack_units(
                    top_level,
                    _split_alignment(data),
                    max_serialized_chars,
                    max_absence_packet_chars,
                    skip_oversized=skip_oversized,
                )
                packets.extend(packed.packets)
                skipped_packets.extend(packed.skipped_packets)
        packed = _pack_units(
            top_level,
            [unit for unit in unassigned_units if unit.top_level_section == top_level],
            max_serialized_chars,
            max_absence_packet_chars,
            skip_oversized=skip_oversized,
        )
        packets.extend(packed.packets)
        skipped_packets.extend(packed.skipped_packets)

    return PacketBuildResult(tuple(packets), tuple(skipped_packets))


def _pack_units(
    top_level: str,
    units: Sequence[_PacketUnit],
    max_serialized_chars: int,
    max_absence_packet_chars: int,
    *,
    skip_oversized: bool = False,
) -> PacketBuildResult:
    return _pack_units_with_policy(
        top_level,
        units,
        max_serialized_chars,
        max_absence_packet_chars,
        skip_oversized=skip_oversized,
    )


def _packet_chars(packet: AssessmentPacket) -> int:
    return len(safe_packet_json(packet))


def _pack_units_with_policy(
    top_level: str,
    units: Sequence[_PacketUnit],
    max_serialized_chars: int,
    max_absence_packet_chars: int,
    *,
    skip_oversized: bool,
) -> PacketBuildResult:
    packets: list[AssessmentPacket] = []
    skipped_packets: list[SkippedAssessmentPacket] = []
    current: list[_PacketUnit] = []
    for unit in sorted(units, key=_unit_sort_key):
        single = _packet_from_units(top_level, [unit])
        unit_limit = max_serialized_chars if unit.candidates else max_absence_packet_chars
        if _packet_chars(single) > unit_limit:
            split_units = _split_oversized_unit(
                unit,
                max_serialized_chars,
                max_absence_packet_chars,
            )
            if split_units is None:
                if current:
                    packets.append(_packet_from_units(top_level, current))
                    current = []
                if skip_oversized:
                    serialized_chars = _packet_chars(single)
                    skipped_packets.append(
                        SkippedAssessmentPacket(
                            packet_id=single.packet_id,
                            top_level_section=top_level,
                            serialized_chars=serialized_chars,
                            max_serialized_chars=unit_limit,
                            reason="max_serialized_chars_exceeded",
                        )
                    )
                    continue
                raise ValueError(
                    f"indivisible assessment unit exceeds {max_serialized_chars} serialized characters"
                )
            units_to_pack = split_units
        else:
            units_to_pack = (unit,)

        for unit_to_pack in units_to_pack:
            trial = [*current, unit_to_pack]
            packet = _packet_from_units(top_level, trial)
            trial_limit = (
                max_serialized_chars
                if any(item.candidates for item in trial)
                else max_absence_packet_chars
            )
            if _packet_chars(packet) <= trial_limit:
                current = trial
                continue
            if current:
                packets.append(_packet_from_units(top_level, current))
            current = [unit_to_pack]
    if current:
        packets.append(_packet_from_units(top_level, current))
    return PacketBuildResult(tuple(packets), tuple(skipped_packets))


def _split_oversized_unit(
    unit: _PacketUnit,
    max_serialized_chars: int,
    max_absence_packet_chars: int,
) -> tuple[_PacketUnit, ...] | None:
    """Split a candidate-bearing unit without dropping its evidence context."""

    if not unit.candidates:
        return _split_evidence_residual(unit, unit.evidence, max_absence_packet_chars)

    candidate_units: list[_PacketUnit] = []
    candidate_evidence_ids: set[str] = set()
    for candidate in sorted(unit.candidates, key=lambda item: item.finding_id):
        evidence_ids = set(candidate.old_evidence_ids + candidate.new_evidence_ids)
        candidate_evidence_ids.update(evidence_ids)
        candidate_unit = _slice_unit(
            unit,
            candidates=(candidate,),
            evidence=tuple(item for item in unit.evidence if item.evidence_id in evidence_ids),
            unit_key_suffix=("candidate", candidate.finding_id),
        )
        if _packet_chars(_packet_from_units(unit.top_level_section, [candidate_unit])) > (
            max_serialized_chars
        ):
            return None
        candidate_units.append(candidate_unit)

    residual_evidence = tuple(
        item for item in unit.evidence if item.evidence_id not in candidate_evidence_ids
    )
    residual_units = _split_evidence_residual(
        unit,
        residual_evidence,
        max_absence_packet_chars,
    )
    if residual_units is None:
        return None
    return (*candidate_units, *residual_units)


def _split_evidence_residual(
    unit: _PacketUnit,
    evidence: Sequence[EvidenceRef],
    max_serialized_chars: int,
) -> tuple[_PacketUnit, ...] | None:
    if not evidence:
        return ()

    chunks: list[_PacketUnit] = []
    current: list[EvidenceRef] = []
    for item in evidence:
        trial = [*current, item]
        trial_unit = _slice_unit(
            unit,
            candidates=(),
            evidence=tuple(trial),
            unit_key_suffix=("evidence", item.evidence_id),
        )
        if _packet_chars(_packet_from_units(unit.top_level_section, [trial_unit])) <= (
            max_serialized_chars
        ):
            current = trial
            continue
        if not current:
            return None
        chunks.append(
            _slice_unit(
                unit,
                candidates=(),
                evidence=tuple(current),
                unit_key_suffix=("evidence", current[0].evidence_id),
            )
        )
        current = [item]

    if current:
        chunks.append(
            _slice_unit(
                unit,
                candidates=(),
                evidence=tuple(current),
                unit_key_suffix=("evidence", current[0].evidence_id),
            )
        )
    return tuple(chunks)


def _slice_unit(
    unit: _PacketUnit,
    *,
    candidates: Sequence[CandidateFinding],
    evidence: Sequence[EvidenceRef],
    unit_key_suffix: tuple[str, ...],
) -> _PacketUnit:
    evidence = _unique_evidence(evidence)
    evidence_ids = {item.evidence_id for item in evidence}
    facts_by_side = {
        side: tuple(
            fact
            for fact_side, fact in unit.facts
            if fact_side == side and (not fact.evidence_ids or evidence_ids.intersection(fact.evidence_ids))
        )
        for side in ("old", "new")
    }
    facts = tuple(
        [("old", fact) for fact in _bounded_facts(facts_by_side["old"], evidence_ids)]
        + [("new", fact) for fact in _bounded_facts(facts_by_side["new"], evidence_ids)]
    )
    sections = tuple(
        (
            side,
            _bounded_section(
                section,
                tuple(fact for fact_side, fact in facts if fact_side == side),
                evidence_ids,
            ),
        )
        for side, section in unit.sections
    )
    return _PacketUnit(
        top_level_section=unit.top_level_section,
        alignment_ids=unit.alignment_ids,
        candidates=tuple(sorted(candidates, key=lambda item: item.finding_id)),
        evidence=evidence,
        facts=facts,
        sections=sections,
        alignments=unit.alignments,
        unit_key=(*unit.unit_key, *unit_key_suffix),
    )


def assess_packets(
    packets: Sequence[AssessmentPacket],
    runner: AssessmentRunner,
    *,
    max_serialized_chars: int = DEFAULT_MAX_SERIALIZED_CHARS,
    skipped_packets: Sequence[SkippedAssessmentPacket] = (),
) -> AssessmentBatch:
    """Assess packets, repairing one malformed model response at most once."""

    if max_serialized_chars <= 0:
        raise ValueError("max_serialized_chars must be positive")

    packet_results: list[PacketResult] = []
    deterministic_by_id = {
        candidate.finding_id: candidate for packet in packets for candidate in packet.candidates
    }
    merged: dict[str, AssessedFinding] = {}

    total_packets = len(packets)
    for packet_index, packet in enumerate(packets, start=1):
        started_at = time.monotonic()
        serialized_chars = _packet_chars(packet)
        LOGGER.info(
            "LLM packet started packet_id=%s index=%d/%d section=%s candidates=%d "
            "serialized_chars=%d",
            packet.packet_id,
            packet_index,
            total_packets,
            packet.top_level_section,
            len(packet.candidates),
            serialized_chars,
        )
        try:
            initial = runner.run(packet)
        except Exception as exc:
            LOGGER.error(
                "LLM packet failed packet_id=%s index=%d/%d error_type=%s elapsed_ms=%d",
                packet.packet_id,
                packet_index,
                total_packets,
                type(exc).__name__,
                int((time.monotonic() - started_at) * 1000),
            )
            raise
        result = initial
        model_packet_id = packet.packet_id
        if _needs_schema_repair(initial):
            LOGGER.info(
                "LLM packet schema repair started packet_id=%s index=%d/%d error_code=%s",
                packet.packet_id,
                packet_index,
                total_packets,
                initial.error_code or "unknown",
            )
            repair_packet = _repair_packet(packet, initial, max_serialized_chars)
            repaired = runner.run(repair_packet)
            LOGGER.info(
                "LLM packet schema repair completed packet_id=%s index=%d/%d complete=%s "
                "error_code=%s",
                packet.packet_id,
                packet_index,
                total_packets,
                repaired.complete,
                repaired.error_code or "none",
            )
            model_packet_id = packet.packet_id
            result = _normalize_packet_result(
                repaired,
                packet.packet_id,
                warnings=(*initial.warnings, "schema_repair_attempted"),
            )
            result = result.model_copy(
                update={
                    "stats": {
                        **_sanitize_final_stats(result.stats),
                        "repair_attempted": True,
                        "repair_initial_error_code": initial.error_code,
                        "repair_initial_session_id": initial.session_id,
                    }
                }
            )
        else:
            result = _normalize_packet_result(initial, packet.packet_id)

        LOGGER.info(
            "LLM packet completed packet_id=%s index=%d/%d complete=%s findings=%d "
            "error_code=%s elapsed_ms=%d",
            packet.packet_id,
            packet_index,
            total_packets,
            result.complete,
            len(result.findings),
            result.error_code or "none",
            int((time.monotonic() - started_at) * 1000),
        )

        packet_results.append(result)
        if result.complete:
            packet_candidates = tuple(packet.candidates)
            for finding in result.findings:
                merged_finding = _merge_model_finding(
                    finding,
                    packet_candidates,
                    model_packet_id,
                )
                merged[merged_finding.finding_id] = _prefer_finding(
                    merged.get(merged_finding.finding_id), merged_finding
                )

    for candidate in sorted(deterministic_by_id.values(), key=lambda item: item.finding_id):
        if candidate.finding_id not in merged:
            merged[candidate.finding_id] = _retained_candidate(candidate)

    findings = tuple(sorted(merged.values(), key=lambda finding: finding.finding_id))
    return AssessmentBatch(
        packets=tuple(packet_results),
        findings=findings,
        complete=not skipped_packets and all(result.complete for result in packet_results),
        skipped_packets=tuple(skipped_packets),
    )


def _top_level_section(section: BenefitSection) -> str:
    return section.category


def _alignment_sort_key(
    alignment: SectionAlignment,
    old_section: BenefitSection | None,
    new_section: BenefitSection | None,
) -> tuple[Any, ...]:
    sections = tuple(section for section in (old_section, new_section) if section is not None)
    top_level = _top_level_section(sections[0]) if sections else ""
    old_page = old_section.page_start if old_section is not None else 10**9
    new_page = new_section.page_start if new_section is not None else 10**9
    return top_level, old_page, new_page, alignment.alignment_id


def _unit_sort_key(unit: _PacketUnit) -> tuple[Any, ...]:
    old_page = min(
        (section.page_start for side, section in unit.sections if side == "old"),
        default=10**9,
    )
    new_page = min(
        (section.page_start for side, section in unit.sections if side == "new"),
        default=10**9,
    )
    return (
        unit.top_level_section,
        old_page,
        new_page,
        unit.alignment_ids,
        tuple(candidate.finding_id for candidate in unit.candidates),
        unit.unit_key,
    )


def _assign_candidates(
    candidates: Sequence[CandidateFinding],
    alignments: Sequence[SectionAlignment],
    old_sections: dict[str, BenefitSection],
    new_sections: dict[str, BenefitSection],
    old_facts: dict[str, tuple[BenefitFact, ...]],
    new_facts: dict[str, tuple[BenefitFact, ...]],
    old_evidence: dict[str, tuple[EvidenceRef, ...]],
    new_evidence: dict[str, tuple[EvidenceRef, ...]],
) -> dict[str | None, list[CandidateFinding]]:
    alignment_evidence: dict[str, tuple[set[str], set[str]]] = {}
    alignment_categories: dict[str, str] = {}
    for alignment in alignments:
        old_section = old_sections.get(alignment.old_section_id or "")
        new_section = new_sections.get(alignment.new_section_id or "")
        alignment_evidence[alignment.alignment_id] = (
            _section_evidence_ids(old_section, old_facts),
            _section_evidence_ids(new_section, new_facts),
        )
        section = new_section or old_section
        if section is not None:
            alignment_categories[alignment.alignment_id] = _top_level_section(section)

    result: dict[str | None, list[CandidateFinding]] = {}
    for candidate in candidates:
        matches: list[tuple[int, str]] = []
        for alignment_id, (old_ids, new_ids) in alignment_evidence.items():
            overlap = len(old_ids.intersection(candidate.old_evidence_ids)) + len(
                new_ids.intersection(candidate.new_evidence_ids)
            )
            if overlap:
                matches.append((overlap, alignment_id))
        if matches:
            target = max(matches, key=lambda item: (item[0], item[1]))[1]
        else:
            category_matches = [
                alignment_id
                for alignment_id, category in alignment_categories.items()
                if category == candidate.benefit_category
            ]
            target = min(category_matches) if category_matches else None
        result.setdefault(target, []).append(candidate)
    for group in result.values():
        group.sort(key=lambda item: item.finding_id)
    return result


def _alignment_evidence(
    old_section: BenefitSection | None,
    new_section: BenefitSection | None,
    old_facts: dict[str, tuple[BenefitFact, ...]],
    new_facts: dict[str, tuple[BenefitFact, ...]],
    old_evidence: dict[str, tuple[EvidenceRef, ...]],
    new_evidence: dict[str, tuple[EvidenceRef, ...]],
    candidates: Sequence[CandidateFinding],
) -> tuple[EvidenceRef, ...]:
    refs: list[EvidenceRef] = []
    for section, facts, evidence in (
        (old_section, old_facts, old_evidence),
        (new_section, new_facts, new_evidence),
    ):
        if section is None:
            continue
        ids = list(section.evidence_ids)
        for fact in facts.get(section.section_id, ()):
            ids.extend(fact.evidence_ids)
        for candidate in candidates:
            ids.extend(
                candidate.old_evidence_ids
                if evidence is old_evidence
                else candidate.new_evidence_ids
            )
        for evidence_id in dict.fromkeys(ids):
            refs.extend(evidence.get(evidence_id, ()))
    return _unique_evidence(refs)


def _split_alignment(data: _AlignmentData) -> list[_PacketUnit]:
    evidence = tuple(sorted(data.evidence, key=_evidence_sort_key))
    if not evidence:
        return [
            _unit(
                data,
                data.alignment.alignment_id,
                data.candidates,
                (),
                data.old_facts,
                data.new_facts,
            )
        ]

    groups: dict[tuple[str, ...], list[EvidenceRef]] = {}
    evidence_group: dict[tuple[str, str], tuple[str, ...]] = {}
    for item in evidence:
        context = item.table_context
        if context is None:
            group_key = ("text", item.source_sha256, "/".join(item.section_path))
        else:
            group_key = (
                "table-row",
                item.source_sha256,
                context.table_id,
                str(context.row_index),
            )
        groups.setdefault(group_key, []).append(item)
        evidence_group[(item.source_sha256, item.evidence_id)] = group_key

    # Footnotes and qualifier evidence are part of the same source-side row unit.
    table_groups = [key for key in groups if key[0] == "table-row"]

    def move_to_groups(item: EvidenceRef, targets: Sequence[tuple[str, ...]]) -> None:
        if not targets:
            return
        source_key = evidence_group[(item.source_sha256, item.evidence_id)]
        for target in targets:
            if item not in groups[target]:
                groups[target].append(item)
        evidence_group[(item.source_sha256, item.evidence_id)] = targets[0]
        if source_key not in targets and item in groups.get(source_key, ()):
            groups[source_key].remove(item)
            if not groups[source_key]:
                groups.pop(source_key)

    for item in evidence:
        if item.table_context is not None:
            continue
        linked_groups = sorted(
            {
                evidence_group[(table_item.source_sha256, table_item.evidence_id)]
                for fact in (*data.old_facts, *data.new_facts)
                if item.evidence_id in fact.evidence_ids
                for table_item in evidence
                if table_item.table_context is not None
                and table_item.evidence_id in fact.evidence_ids
                and table_item.source_sha256 == item.source_sha256
            }
        )
        marker_match = _FOOTNOTE_PATTERN.match(item.excerpt)
        if not linked_groups and marker_match:
            marker = marker_match.group(1)
            linked_groups = sorted(
                {
                    evidence_group[(table_item.source_sha256, table_item.evidence_id)]
                    for table_item in evidence
                    if table_item.table_context is not None
                    and table_item.source_sha256 == item.source_sha256
                    and f"[{marker}]" in table_item.excerpt
                }
            )
        if not linked_groups and marker_match:
            # An unlinked/shared footnote is conservatively retained with every
            # table row from the same source rather than assigned to one row.
            linked_groups = sorted(
                {group_key for group_key in table_groups if group_key[1] == item.source_sha256}
            )
        if linked_groups:
            move_to_groups(item, linked_groups)

    group_keys = sorted(groups)
    parent = {key: key for key in group_keys}

    def find(key: tuple[str, ...]) -> tuple[str, ...]:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left: tuple[str, ...], right: tuple[str, ...]) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    candidate_groups: dict[str, set[tuple[str, ...]]] = {}
    for candidate in data.candidates:
        matched: set[tuple[str, ...]] = set()
        for item in evidence:
            if item.evidence_id in candidate.old_evidence_ids + candidate.new_evidence_ids:
                matched.add(evidence_group[(item.source_sha256, item.evidence_id)])
        candidate_groups[candidate.finding_id] = matched
        matched_list = sorted(matched)
        for left, right in pairwise(matched_list):
            union(left, right)

    component_evidence: dict[tuple[str, ...], list[EvidenceRef]] = {}
    for group_key in group_keys:
        component_evidence.setdefault(find(group_key), []).extend(groups[group_key])
    component_candidates: dict[tuple[str, ...], list[CandidateFinding]] = {}
    first_component = min(component_evidence)
    for candidate in data.candidates:
        roots = sorted({find(group) for group in candidate_groups[candidate.finding_id]})
        target = roots[0] if roots else first_component
        component_candidates.setdefault(target, []).append(candidate)

    units: list[_PacketUnit] = []
    for root in sorted(component_evidence):
        unit_evidence = tuple(_unique_evidence(component_evidence[root]))
        unit_candidates = tuple(
            sorted(component_candidates.get(root, ()), key=lambda item: item.finding_id)
        )
        unit_facts = _facts_for_evidence(data, unit_evidence)
        units.append(
            _unit(
                data,
                data.alignment.alignment_id,
                unit_candidates,
                unit_evidence,
                unit_facts[0],
                unit_facts[1],
                unit_key=root,
            )
        )
    return units


def _unit(
    data: _AlignmentData,
    alignment_id: str | tuple[str, ...],
    candidates: Sequence[CandidateFinding],
    evidence: Sequence[EvidenceRef],
    old_facts: Sequence[BenefitFact],
    new_facts: Sequence[BenefitFact],
    *,
    unit_key: tuple[str, ...] = (),
) -> _PacketUnit:
    unit_evidence = _unique_evidence(evidence)
    unit_evidence_ids = {item.evidence_id for item in unit_evidence}
    bounded_old_facts = _bounded_facts(old_facts, unit_evidence_ids)
    bounded_new_facts = _bounded_facts(new_facts, unit_evidence_ids)
    return _PacketUnit(
        top_level_section=data.top_level_section,
        alignment_ids=(alignment_id,) if isinstance(alignment_id, str) else alignment_id,
        candidates=tuple(sorted(candidates, key=lambda item: item.finding_id)),
        evidence=unit_evidence,
        facts=tuple(
            [("old", fact) for fact in bounded_old_facts]
            + [("new", fact) for fact in bounded_new_facts]
        ),
        sections=tuple(
            [
                ("old", _bounded_section(section, bounded_old_facts, unit_evidence_ids))
                for section in data.old_sections
            ]
            + [
                ("new", _bounded_section(section, bounded_new_facts, unit_evidence_ids))
                for section in data.new_sections
            ]
        ),
        alignments=(data.alignment,),
        unit_key=unit_key or (data.alignment.alignment_id,),
    )


def _facts_for_evidence(
    data: _AlignmentData,
    evidence: Sequence[EvidenceRef],
) -> tuple[tuple[BenefitFact, ...], tuple[BenefitFact, ...]]:
    evidence_ids = {item.evidence_id for item in evidence}
    packet_row_evidence_ids = {
        item.evidence_id for item in evidence if item.table_context is not None
    }
    alignment_row_evidence_ids = {
        item.evidence_id for item in data.evidence if item.table_context is not None
    }

    def facts_for_side(facts: Sequence[BenefitFact]) -> tuple[BenefitFact, ...]:
        selected: list[BenefitFact] = []
        for fact in facts:
            fact_evidence_ids = set(fact.evidence_ids)
            row_evidence_ids = fact_evidence_ids.intersection(alignment_row_evidence_ids)
            if row_evidence_ids:
                if not row_evidence_ids.intersection(packet_row_evidence_ids):
                    continue
            elif fact_evidence_ids and not fact_evidence_ids.intersection(evidence_ids):
                continue
            selected.append(fact)
        return _bounded_facts(selected, evidence_ids)

    old = facts_for_side(data.old_facts)
    new = facts_for_side(data.new_facts)
    if not old and not new and not evidence_ids:
        return _bounded_facts(data.old_facts, evidence_ids), _bounded_facts(
            data.new_facts, evidence_ids
        )
    return old, new


def _bounded_facts(facts: Iterable[BenefitFact], evidence_ids: set[str]) -> tuple[BenefitFact, ...]:
    bounded: list[BenefitFact] = []
    for fact in facts:
        if fact.evidence_ids and not evidence_ids.intersection(fact.evidence_ids):
            continue
        bounded.append(
            fact.model_copy(
                update={
                    "evidence_ids": tuple(
                        evidence_id
                        for evidence_id in fact.evidence_ids
                        if evidence_id in evidence_ids
                    )
                }
            )
        )
    return tuple(bounded)


def _bounded_section(
    section: BenefitSection,
    facts: Sequence[BenefitFact],
    evidence_ids: set[str],
) -> BenefitSection:
    bounded_fact_ids = tuple(fact.fact_id for fact in facts)
    bounded_evidence_ids = [
        evidence_id for evidence_id in section.evidence_ids if evidence_id in evidence_ids
    ]
    for fact in facts:
        for evidence_id in fact.evidence_ids:
            if evidence_id not in bounded_evidence_ids:
                bounded_evidence_ids.append(evidence_id)
    return section.model_copy(
        update={
            "fact_ids": bounded_fact_ids,
            "evidence_ids": tuple(bounded_evidence_ids),
        }
    )


def _merge_packet_facts(
    units: Sequence[_PacketUnit],
) -> tuple[tuple[str, BenefitFact], ...]:
    merged: dict[tuple[str, str], tuple[str, BenefitFact]] = {}
    for unit in units:
        for side, fact in unit.facts:
            key = (side, fact.fact_id)
            current = merged.get(key)
            if current is None:
                merged[key] = (side, fact)
                continue
            merged[key] = (
                side,
                current[1].model_copy(
                    update={
                        "evidence_ids": _unique_strings(
                            (*current[1].evidence_ids, *fact.evidence_ids)
                        )
                    }
                ),
            )
    return tuple(sorted(merged.values(), key=lambda item: (item[0], item[1].fact_id)))


def _merge_packet_sections(
    units: Sequence[_PacketUnit],
) -> tuple[tuple[str, BenefitSection], ...]:
    merged: dict[tuple[str, str], tuple[str, BenefitSection]] = {}
    for unit in units:
        for side, section in unit.sections:
            key = (side, section.section_id)
            current = merged.get(key)
            if current is None:
                merged[key] = (side, section)
                continue
            merged[key] = (
                side,
                current[1].model_copy(
                    update={
                        "fact_ids": _unique_strings((*current[1].fact_ids, *section.fact_ids)),
                        "evidence_ids": _unique_strings(
                            (*current[1].evidence_ids, *section.evidence_ids)
                        ),
                    }
                ),
            )
    return tuple(
        sorted(merged.values(), key=lambda item: (item[0], item[1].page_start, item[1].section_id))
    )


def _unique_strings(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _packet_from_units(top_level: str, units: Sequence[_PacketUnit]) -> AssessmentPacket:
    alignment_ids = tuple(sorted({item for unit in units for item in unit.alignment_ids}))
    candidates = tuple(
        sorted(
            {
                candidate.finding_id: candidate for unit in units for candidate in unit.candidates
            }.values(),
            key=lambda item: item.finding_id,
        )
    )
    evidence = tuple(
        sorted(
            _unique_evidence(item for unit in units for item in unit.evidence),
            key=_evidence_sort_key,
        )
    )
    facts = _merge_packet_facts(units)
    sections = _merge_packet_sections(units)
    alignments = tuple(
        sorted(
            {
                alignment.alignment_id: alignment for unit in units for alignment in unit.alignments
            }.values(),
            key=lambda item: item.alignment_id,
        )
    )
    unit_keys = tuple(sorted(key for unit in units for key in unit.unit_key))
    packet_id = _packet_id(top_level, alignment_ids, candidates, evidence, unit_keys)
    return AssessmentPacket(
        packet_id=packet_id,
        top_level_section=top_level,
        alignment_ids=alignment_ids,
        candidates=candidates,
        evidence=evidence,
        rubric=_rubric(top_level, candidates, evidence, facts, sections, alignments),
        response_schema=_response_schema(),
    )


def _rubric(
    top_level: str,
    candidates: Sequence[CandidateFinding],
    evidence: Sequence[EvidenceRef],
    facts: Sequence[tuple[str, BenefitFact]],
    sections: Sequence[tuple[str, BenefitSection]],
    alignments: Sequence[SectionAlignment],
) -> str:
    context = {
        "top_level_section": top_level,
        "packet_coverage_counters": {
            "alignment_count": len(alignments),
            "candidate_count": len(candidates),
            "evidence_count": len(evidence),
            "old_page_count": _page_count(sections, "old"),
            "new_page_count": _page_count(sections, "new"),
        },
        "candidate_checklist": [candidate.model_dump(mode="json") for candidate in candidates],
        "absence_search_records": [
            {
                "alignment_id": alignment.alignment_id,
                "old_section_id": alignment.old_section_id,
                "new_section_id": alignment.new_section_id,
                "search_terms": list(alignment.absence_search_terms),
            }
            for alignment in alignments
        ],
        "structured_sections": [
            {"side": side, **section.model_dump(mode="json")} for side, section in sections
        ],
        "structured_facts": [
            {"side": side, **fact.model_dump(mode="json")} for side, fact in facts
        ],
        "evidence_dictionary": [item.evidence_id for item in evidence],
    }
    return (
        f"{ASSESS_PROMPT.strip()}\n\n"
        "The packet includes a candidate checklist, an evidence dictionary, an absence-search record, "
        "and packet coverage counters.\n\n"
        f"PACKET CONTEXT (JSON):\n{_json(context)}"
    )


def _page_count(sections: Sequence[tuple[str, BenefitSection]], side: str) -> int:
    return len(
        {
            page
            for section_side, section in sections
            if section_side == side
            for page in range(section.page_start, section.page_end + 1)
        }
    )


def _response_schema() -> dict[str, Any]:
    finding_schema = AssessedFinding.model_json_schema()
    definitions = finding_schema.pop("$defs", {})
    return {
        "$defs": definitions,
        "type": "object",
        "additionalProperties": False,
        "required": ["packet_id", "findings"],
        "properties": {
            "packet_id": {"type": "string"},
            "findings": {"type": "array", "items": finding_schema},
        },
    }


def _packet_id(
    top_level: str,
    alignment_ids: Sequence[str],
    candidates: Sequence[CandidateFinding],
    evidence: Sequence[EvidenceRef],
    unit_keys: Sequence[str],
) -> str:
    payload = {
        "top_level": top_level,
        "alignment_ids": list(alignment_ids),
        "candidate_ids": [candidate.finding_id for candidate in candidates],
        "evidence_ids": [item.evidence_id for item in evidence],
        "unit_keys": list(unit_keys),
    }
    digest = hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()[:16]
    return f"packet:{top_level}:{digest}"


def _needs_schema_repair(result: PacketResult) -> bool:
    return not result.complete and result.error_code in {
        "malformed_inner_schema",
        "openrouter_malformed_response",
        "openrouter_schema_invalid",
    }


def _repair_packet(
    packet: AssessmentPacket,
    result: PacketResult,
    max_serialized_chars: int = DEFAULT_MAX_SERIALIZED_CHARS,
) -> AssessmentPacket:
    if max_serialized_chars <= 0:
        raise ValueError("max_serialized_chars must be positive")

    validation_errors = result.stats.get(
        "validation_errors", result.error_code or "unknown schema error"
    )
    original_response = result.stats.get(
        "raw_response", result.stats.get("response", "unavailable")
    )
    if not isinstance(validation_errors, str):
        validation_errors = _json(validation_errors)
    if not isinstance(original_response, str):
        original_response = _json(original_response)

    rubric_prefix = f"{REPAIR_PROMPT.strip()}\n\nValidation errors:\n"
    response_prefix = "\n\nOriginal response:\n"

    def packet_for(rubric: str) -> AssessmentPacket:
        return packet.model_copy(update={"rubric": rubric})

    def fits(rubric: str) -> bool:
        return _packet_chars(packet_for(rubric)) <= max_serialized_chars

    full_rubric = f"{rubric_prefix}{validation_errors}{response_prefix}{original_response}"
    if fits(full_rubric):
        return packet_for(full_rubric)

    marker_rubric = (
        f"{rubric_prefix}{validation_errors}{response_prefix}{_REPAIR_TRUNCATION_MARKER}"
    )
    if fits(marker_rubric):
        low = 0
        high = len(original_response)
        while low < high:
            middle = (low + high + 1) // 2
            candidate = (
                f"{rubric_prefix}{validation_errors}{response_prefix}"
                f"{original_response[:middle]}{_REPAIR_TRUNCATION_MARKER}"
            )
            if fits(candidate):
                low = middle
            else:
                high = middle - 1
        bounded_rubric = (
            f"{rubric_prefix}{validation_errors}{response_prefix}"
            f"{original_response[:low]}{_REPAIR_TRUNCATION_MARKER}"
        )
        return packet_for(bounded_rubric)

    # The source packet is already bounded, so progressively shortening the
    # diagnostic context leaves room for a repair instruction and marker.
    low = 0
    high = len(validation_errors)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = (
            f"{rubric_prefix}{validation_errors[:middle]}{response_prefix}"
            f"{_REPAIR_TRUNCATION_MARKER}"
        )
        if fits(candidate):
            low = middle
        else:
            high = middle - 1
    compact_rubric = (
        f"{rubric_prefix}{validation_errors[:low]}{response_prefix}{_REPAIR_TRUNCATION_MARKER}"
    )
    if fits(compact_rubric):
        return packet_for(compact_rubric)

    minimal_rubric = f"Validation errors:\n{validation_errors[:low]}\n{_REPAIR_TRUNCATION_MARKER}"
    if fits(minimal_rubric):
        return packet_for(minimal_rubric)
    raise ValueError(
        f"unable to fit schema-repair packet within {max_serialized_chars} serialized characters"
    )


def _sanitize_final_stats(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _sanitize_final_stats(item)
            for key, item in value.items()
            if key not in {"raw_response", "response"}
        }
    if isinstance(value, list):
        return [_sanitize_final_stats(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_final_stats(item) for item in value)
    return value


def _normalize_packet_result(
    result: PacketResult,
    packet_id: str,
    *,
    warnings: Sequence[str] = (),
) -> PacketResult:
    merged_warnings = tuple(dict.fromkeys((*result.warnings, *warnings)))
    return result.model_copy(update={"packet_id": packet_id, "warnings": merged_warnings})


def _merge_model_finding(
    finding: AssessedFinding,
    candidates: Sequence[CandidateFinding],
    model_packet_id: str,
) -> AssessedFinding:
    candidate = _matching_candidate(finding, candidates)
    model_packet_ids = tuple(dict.fromkeys((*finding.model_packet_ids, model_packet_id)))
    if candidate is None:
        if any(item.finding_id == finding.finding_id for item in candidates):
            return finding.model_copy(
                update={
                    "finding_id": f"model:{model_packet_id}:{finding.finding_id}",
                    "model_packet_ids": model_packet_ids,
                }
            )
        return finding.model_copy(update={"model_packet_ids": model_packet_ids})
    detector_sources = tuple(
        dict.fromkeys((*candidate.detector_sources, *finding.detector_sources))
    )
    return finding.model_copy(
        update={
            "finding_id": candidate.finding_id,
            "detector_sources": detector_sources,
            "model_packet_ids": model_packet_ids,
        }
    )


def _matching_candidate(
    finding: AssessedFinding,
    candidates: Sequence[CandidateFinding],
) -> CandidateFinding | None:
    for candidate in candidates:
        if _same_signature(finding, candidate):
            return candidate
    for candidate in candidates:
        if (
            finding.change_type == candidate.change_type
            and _normalized_value(finding.old_value) == _normalized_value(candidate.old_value)
            and _normalized_value(finding.new_value) == _normalized_value(candidate.new_value)
            and _overlap(finding.old_evidence_ids, candidate.old_evidence_ids)
            and _overlap(finding.new_evidence_ids, candidate.new_evidence_ids)
        ):
            return candidate
    return None


def _same_signature(left: CandidateFinding, right: CandidateFinding) -> bool:
    return (
        left.change_type == right.change_type
        and _normalized_value(left.old_value) == _normalized_value(right.old_value)
        and _normalized_value(left.new_value) == _normalized_value(right.new_value)
        and tuple(sorted(left.old_evidence_ids)) == tuple(sorted(right.old_evidence_ids))
        and tuple(sorted(left.new_evidence_ids)) == tuple(sorted(right.new_evidence_ids))
    )


def _normalized_value(value: str | None) -> str | None:
    return " ".join((value or "").lower().split()) or None


def _overlap(left: Iterable[str], right: Iterable[str]) -> bool:
    return bool(set(left).intersection(right))


def _retained_candidate(candidate: CandidateFinding) -> AssessedFinding:
    return AssessedFinding(
        **candidate.model_dump(),
        materiality=baseline_materiality(candidate),
        broker_impact="Deterministic candidate retained for investigation; model assessment was unavailable or omitted it.",
        confidence=0.0,
        evidence_status=EvidenceStatus.PARTIAL,
        review_status=ReviewStatus.PROVISIONAL_MACHINE_ASSISTED,
        model_packet_ids=(),
        verification_notes=("Retained from deterministic detector output.",),
    )


def _prefer_finding(
    existing: AssessedFinding | None,
    incoming: AssessedFinding,
) -> AssessedFinding:
    if existing is None:
        return incoming
    model_packet_ids = tuple(
        dict.fromkeys((*existing.model_packet_ids, *incoming.model_packet_ids))
    )
    detector_sources = tuple(
        dict.fromkeys((*existing.detector_sources, *incoming.detector_sources))
    )
    return existing.model_copy(
        update={"model_packet_ids": model_packet_ids, "detector_sources": detector_sources}
    )


def _facts_by_section(inventory: DocumentInventory) -> dict[str, tuple[BenefitFact, ...]]:
    facts_by_id = {fact.fact_id: fact for fact in inventory.facts}
    result: dict[str, list[BenefitFact]] = {}
    for section in inventory.sections:
        selected = [facts_by_id[fact_id] for fact_id in section.fact_ids if fact_id in facts_by_id]
        if not selected:
            selected = [fact for fact in inventory.facts if fact.section_id == section.section_id]
        result.setdefault(section.section_id, []).extend(selected)
    for fact in inventory.facts:
        result.setdefault(fact.section_id, []).append(fact)
    return {
        section_id: tuple({fact.fact_id: fact for fact in facts}.values())
        for section_id, facts in result.items()
    }


def _section_evidence_ids(
    section: BenefitSection | None,
    facts_by_section: dict[str, tuple[BenefitFact, ...]] | None = None,
) -> set[str]:
    if section is None:
        return set()
    ids = set(section.evidence_ids)
    for fact in (facts_by_section or {}).get(section.section_id, ()):
        ids.update(fact.evidence_ids)
    return ids


def _evidence_by_id(evidence: Sequence[EvidenceRef]) -> dict[str, tuple[EvidenceRef, ...]]:
    result: dict[str, list[EvidenceRef]] = {}
    for item in evidence:
        result.setdefault(item.evidence_id, []).append(item)
    return {key: tuple(value) for key, value in result.items()}


def _unique_evidence(evidence: Iterable[EvidenceRef]) -> tuple[EvidenceRef, ...]:
    result: dict[tuple[str, str], EvidenceRef] = {}
    for item in evidence:
        result[(item.source_sha256, item.evidence_id)] = item
    return tuple(result.values())


def _evidence_sort_key(item: EvidenceRef) -> tuple[Any, ...]:
    context = item.table_context
    return (
        item.source_filename,
        item.pdf_page,
        item.section_path,
        context.table_id if context is not None else "",
        context.row_index if context is not None else -1,
        context.column_index if context is not None else -1,
        item.evidence_id,
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
