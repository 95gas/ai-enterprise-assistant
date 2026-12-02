from dataclasses import dataclass
from pydantic import BaseModel

from src.common.privacy.pii_redactor import (
    PresidioRedactor,
    redact_document_chunks,
    redact_document_sources,
    redact_nested,
    redact_response_except_answer,
)


@dataclass
class Finding:
    start: int
    end: int
    entity_type: str = "EMAIL_ADDRESS"


@dataclass
class AnonymizedText:
    text: str


class FakeAnalyzer:
    def analyze(self, text, language):
        """Return the fake analysis results."""
        assert language == "en"
        start = text.find("person@example.com")
        return [Finding(start, start + len("person@example.com"))] if start >= 0 else []


class FakeAnonymizer:
    def anonymize(self, text, analyzer_results, operators):
        """Return the fake anonymized text."""
        finding = analyzer_results[0]
        replacement = operators["DEFAULT"].params["new_value"]
        return AnonymizedText(text[: finding.start] + replacement + text[finding.end :])


class ReplaceOperator:
    def __init__(self, params):
        """Initialize this test helper."""
        self.params = params


def test_redacts_detected_text(monkeypatch):
    """Test that redacts detected text."""
    monkeypatch.setenv("PRESIDIO_REDACTION_TEXT", "[redacted]")
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[redacted]"}),
    )

    assert (
        redactor.redact("Contact person@example.com today")
        == "Contact [redacted] today"
    )


def test_redacts_only_pii_entities_and_full_person_names():
    """Test that redacts only pii entities and full person names."""
    text = "Markdown and LaTeX tomorrow. Alice Smith sent this."

    class MixedEntityAnalyzer:
        def analyze(self, text, language):
            """Return the fake analysis results."""
            findings = []
            for value, entity_type in (
                ("Markdown", "PERSON"),
                ("LaTeX", "ORGANIZATION"),
                ("tomorrow", "DATE_TIME"),
                ("Alice Smith", "PERSON"),
            ):
                start = text.index(value)
                findings.append(Finding(start, start + len(value), entity_type))
            return findings

    redactor = PresidioRedactor(
        MixedEntityAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[PII REDACTED]"}),
    )

    assert (
        redactor.redact(text)
        == "Markdown and LaTeX tomorrow. [PII REDACTED] sent this."
    )


def test_redaction_marker_is_idempotent():
    """Test that redaction marker is idempotent."""
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[PII REDACTED]"}),
    )

    redacted = redactor.redact("Contact person@example.com")

    assert redactor.redact(redacted) == redacted


def test_returns_unchanged_text_when_no_entity_is_detected():
    """Test that returns unchanged text when no entity is detected."""
    redactor = PresidioRedactor(FakeAnalyzer(), FakeAnonymizer(), ReplaceOperator({}))

    assert redactor.redact("No personal data") == "No personal data"


def test_empty_text_does_not_call_engines():
    """Test that empty text does not call engines."""

    class UnexpectedAnalyzer:
        def analyze(self, **kwargs):
            """Return the fake analysis results."""
            raise AssertionError("analyzer should not be called for empty input")

    redactor = PresidioRedactor(
        UnexpectedAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({}),
    )

    assert redactor.redact("") == ""


def test_redacts_strings_recursively_without_changing_response_shape():
    """Test that redacts strings recursively without changing response shape."""
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "<REDACTED>"}),
    )
    payload = {
        "answer": "Contact person@example.com",
        "sources": [{"text": "No personal data", "reference_id": 1}],
        "tokens": 7,
    }

    assert redact_nested(payload, redactor) == {
        "answer": "Contact <REDACTED>",
        "sources": [{"text": "No personal data", "reference_id": 1}],
        "tokens": 7,
    }


def test_redacts_pydantic_response_models():
    """Test that redacts pydantic response models."""

    class Model(BaseModel):
        answer: str

    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "<REDACTED>"}),
    )

    assert redact_nested(Model(answer="person@example.com"), redactor) == {
        "answer": "<REDACTED>",
    }


def test_response_preserves_generated_answer_but_redacts_other_fields():
    """Test that response preserves generated answer but redacts other fields."""
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[PII REDACTED]"}),
    )
    response = {
        "answer": "Contact person@example.com",
        "sources": [{"text": "Contact person@example.com"}],
    }

    assert redact_response_except_answer(response, redactor) == {
        "sources": [{"text": "Contact [PII REDACTED]"}],
        "answer": "Contact person@example.com",
    }


def test_chat_name_is_not_masked_in_response_metadata():
    """Test that chat name is not masked in response metadata."""
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[PII REDACTED]"}),
    )
    response = {
        "answer": "The account is ready.",
        "metadata": {
            "chat_name": "person@example.com account setup",
            "llm_model": "test-model",
        },
    }

    assert redact_response_except_answer(response, redactor) == {
        "metadata": {
            "chat_name": "person@example.com account setup",
            "llm_model": "test-model",
        },
        "answer": "The account is ready.",
    }


def test_document_chunk_redaction_masks_text_but_preserves_metadata():
    """Test that document chunk redaction masks text but preserves metadata."""
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[PII REDACTED]"}),
    )
    chunks = [
        {
            "text": "Contact person@example.com",
            "metadata": {
                "filename": "person@example.com.pdf",
                "markdown_table": "| Email | person@example.com |",
                "chunk_number": 2,
            },
        }
    ]

    assert redact_document_chunks(chunks, redactor) == [
        {
            "text": "Contact [PII REDACTED]",
            "metadata": {
                "filename": "person@example.com.pdf",
                "markdown_table": "| Email | [PII REDACTED] |",
                "chunk_number": 2,
            },
        }
    ]


def test_document_source_redaction_does_not_mask_chat_or_web_content():
    """Test that document source redaction does not mask chat or web content."""
    redactor = PresidioRedactor(
        FakeAnalyzer(),
        FakeAnonymizer(),
        ReplaceOperator({"new_value": "[PII REDACTED]"}),
    )
    response = {
        "answer": "Email person@example.com",
        "metadata": {"chat_name": "person@example.com"},
        "sources": [
            {
                "type": "docs",
                "text": "Contact person@example.com",
                "references": [{"text": "Contact person@example.com"}],
                "filename": "person@example.com.pdf",
            },
            {"type": "web", "text": "Contact person@example.com"},
        ],
    }

    assert redact_document_sources(response, redactor) == {
        "answer": "Email person@example.com",
        "metadata": {"chat_name": "person@example.com"},
        "sources": [
            {
                "type": "docs",
                "text": "Contact [PII REDACTED]",
                "references": [{"text": "Contact [PII REDACTED]"}],
                "filename": "person@example.com.pdf",
            },
            {"type": "web", "text": "Contact person@example.com"},
        ],
    }
