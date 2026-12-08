import re
from collections.abc import Sequence
from typing import Any


_CITATION_RE = re.compile(
    r"(?:【(?P<fullwidth>[^】]*)】|\[(?P<bracket>[^\]]*)\]|cite(?P<token>\d+))"
)
_ITEM_RE = re.compile(r"\s*(\d+)\s*(?:[-–]\s*(\d+)\s*)?")


def _citation_ids(value: str) -> list[int]:
    ids: list[int] = []
    for item in value.split(","):
        match = _ITEM_RE.fullmatch(item)
        if not match:
            continue
        start = int(match.group(1))
        end = int(match.group(2) or start)
        # Avoid expanding malformed or unexpectedly enormous ranges.
        if end < start or end - start > 1000:
            continue
        ids.extend(range(start, end + 1))
    return ids


def renumber_citations(
    answer: str, sources: Sequence[Any]
) -> tuple[str, list[Any]]:
    """Renumber answer citations by first appearance and reorder their sources."""
    sources_by_id = {int(source.reference_id): source for source in sources}
    ordered_ids: list[int] = []
    renumbered: dict[int, int] = {}

    def replace(match: re.Match[str]) -> str:
        content = match.group("fullwidth")
        if content is None:
            content = match.group("bracket")
        if content is None:
            content = match.group("token")

        new_ids: list[int] = []
        for source_id in _citation_ids(content):
            if source_id not in sources_by_id:
                continue
            if source_id not in renumbered:
                renumbered[source_id] = len(ordered_ids) + 1
                ordered_ids.append(source_id)
            new_ids.append(renumbered[source_id])
        return f"【{', '.join(map(str, new_ids))}】" if new_ids else ""

    normalized_answer = _CITATION_RE.sub(replace, answer)
    ordered_sources = [sources_by_id[source_id] for source_id in ordered_ids]
    for new_id, source in enumerate(ordered_sources, start=1):
        source.reference_id = new_id
    return normalized_answer, ordered_sources
