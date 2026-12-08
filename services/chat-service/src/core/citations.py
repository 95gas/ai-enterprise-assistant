import re
from typing import Any

_CITATION_PATTERN = re.compile(
    r"(?:\[(?P<square>[\d\s,，\-–—]+)\]"
    r"|【(?P<fullwidth>[\d\s,，\-–—]+)】"
    r"|cite(?P<model_token>[\d\s,，\-–—]+))"
)
_CITATION_NUMBER_PATTERN = re.compile(r"(\d+)\s*(?:[-–—]\s*(\d+))?")


def _citation_body(match: re.Match[str]) -> str:
    return match.group("square") or match.group("fullwidth") or match.group("model_token")


def renumber_citations(answer: str, sources: list[Any]) -> tuple[str, list[Any]]:
    """Renumber cited sources by first appearance and normalize marker syntax.

    Citation IDs are originally assigned across all search results. A final answer
    may use only a subset, which otherwise leaves gaps (for example, `[10]` when
    it is the answer's only citation). This rewrites both the answer and sources
    so their IDs stay in sync. Full-width brackets emitted by some models are
    and model-token markers (``citeN``) are normalized to the requested
    full-width citation form (``【N】``) understood by the client.
    """
    available_ids = {
        source.reference_id for source in sources if source.reference_id is not None
    }
    ordered_ids: list[int] = []
    for citation in _CITATION_PATTERN.finditer(answer):
        for match in _CITATION_NUMBER_PATTERN.finditer(_citation_body(citation)):
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else start
            if end < start:
                start, end = end, start
            ordered_ids.extend(
                reference_id
                for reference_id in sorted(available_ids)
                if start <= reference_id <= end and reference_id not in ordered_ids
            )

    id_map = {reference_id: index for index, reference_id in enumerate(ordered_ids, 1)}
    if not id_map:
        normalized_answer = _CITATION_PATTERN.sub(
            lambda match: f"【{_citation_body(match).strip()}】", answer
        )
        return normalized_answer, []

    def replace_citation(match: re.Match[str]) -> str:
        cited_ids: list[int] = []
        for number_match in _CITATION_NUMBER_PATTERN.finditer(_citation_body(match)):
            start = int(number_match.group(1))
            end = int(number_match.group(2)) if number_match.group(2) else start
            if end < start:
                start, end = end, start
            cited_ids.extend(
                id_map[reference_id]
                for reference_id in ordered_ids
                if start <= reference_id <= end and id_map[reference_id] not in cited_ids
            )
        if not cited_ids:
            return f"【{_citation_body(match).strip()}】"
        return "【" + ", ".join(str(reference_id) for reference_id in cited_ids) + "】"

    answer = _CITATION_PATTERN.sub(replace_citation, answer)
    renumbered_sources = [source for source in sources if source.reference_id in id_map]
    for source in renumbered_sources:
        source.reference_id = id_map[source.reference_id]
    renumbered_sources.sort(key=lambda source: source.reference_id or 0)
    return answer, renumbered_sources
