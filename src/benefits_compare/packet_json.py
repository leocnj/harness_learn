from __future__ import annotations

import re

from benefits_compare.contracts import AssessmentPacket


def safe_packet_json(packet: AssessmentPacket) -> str:
    """Serialize a packet without exposing local paths or PDF filenames."""

    serialized = packet.model_dump_json()
    serialized = re.sub(
        r"(?i)(?:[a-z]:)?(?:/|\\\\)[^\"\s]*?\.pdf",
        "[LOCAL_PDF_REDACTED]",
        serialized,
    )
    serialized = re.sub(
        r'(?i)(?<![a-z0-9])[^\"\s/]+\.pdf',
        "[PDF_REFERENCE_REDACTED]",
        serialized,
    )
    return serialized.replace("/Users/", "[LOCAL_PATH_REDACTED]/")
