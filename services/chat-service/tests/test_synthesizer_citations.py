from types import SimpleNamespace

from src.core.citations import renumber_citations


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


def test_renumber_citations_preserves_numeric_document_citations():
    document_source = SimpleNamespace(reference_id=10, type="docs")

    answer, sources = renumber_citations(
        "The policy applies. [10]", [document_source]
    )

    assert answer == "The policy applies. 【1】"
    assert sources == [document_source]
    assert document_source.reference_id == 1


def test_renumber_citations_normalizes_model_citation_tokens():
    source_13 = SimpleNamespace(reference_id=13)

    answer, sources = renumber_citations(
        "The contract ends in March. cite13", [source_13]
    )

    assert answer == "The contract ends in March. 【1】"
    assert sources == [source_13]
    assert source_13.reference_id == 1


def test_renumber_citations_normalizes_multiple_model_citation_tokens():
    source_2 = SimpleNamespace(reference_id=2)
    source_3 = SimpleNamespace(reference_id=3)

    answer, sources = renumber_citations(
        "DUNE Talent offers recruiting and HR consulting. cite23",
        [source_2, source_3],
    )

    assert answer == "DUNE Talent offers recruiting and HR consulting. 【1, 2】"
    assert sources == [source_2, source_3]
    assert [source.reference_id for source in sources] == [1, 2]


def test_renumber_citations_does_not_guess_provider_turn_source_ids():
    source_1 = SimpleNamespace(reference_id=1)
    source_4 = SimpleNamespace(reference_id=4)

    answer, sources = renumber_citations(
        "DUNE Talent offers HR services. citeturn1turn4",
        [
            source_1,
            SimpleNamespace(reference_id=2),
            SimpleNamespace(reference_id=3),
            source_4,
        ],
    )

    assert answer == "DUNE Talent offers HR services. "
    assert sources == []


def test_renumber_citations_removes_unavailable_provider_turn_tokens():
    source_1 = SimpleNamespace(reference_id=1)

    answer, sources = renumber_citations("A claim. citeturn4", [source_1])

    assert answer == "A claim. "
    assert sources == []
