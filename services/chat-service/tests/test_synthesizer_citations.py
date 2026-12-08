from types import SimpleNamespace

from src.features.rag.chat.core.citations import renumber_citations


def test_renumber_citations_uses_first_appearance_and_normalizes_full_width_brackets():
    source_3 = SimpleNamespace(reference_id=3)
    source_7 = SimpleNamespace(reference_id=7)
    source_10 = SimpleNamespace(reference_id=10)

    answer, sources = renumber_citations(
        "The first fact 【10】, then [3, 10], and finally [7].",
        [source_3, source_7, source_10],
    )

    assert answer == "The first fact 【1】, then 【2, 1】, and finally 【3】."
    assert sources == [source_10, source_3, source_7]
    assert [source.reference_id for source in sources] == [1, 2, 3]


def test_renumber_citations_expands_ranges_using_available_sources():
    source_10 = SimpleNamespace(reference_id=10)
    source_12 = SimpleNamespace(reference_id=12)

    answer, sources = renumber_citations("Facts [10-12].", [source_10, source_12])

    assert answer == "Facts 【1, 2】."
    assert [source.reference_id for source in sources] == [1, 2]


def test_renumber_citations_normalizes_model_citation_tokens():
    source_13 = SimpleNamespace(reference_id=13)

    answer, sources = renumber_citations(
        "The contract ends in March. cite13", [source_13]
    )

    assert answer == "The contract ends in March. 【1】"
    assert sources == [source_13]
    assert source_13.reference_id == 1
