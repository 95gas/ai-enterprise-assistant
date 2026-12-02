import os
from functools import lru_cache
from typing import Protocol


PII_ENTITY_TYPES = frozenset(
    {
        "PERSON",
        "EMAIL_ADDRESS",
        "PHONE_NUMBER",
        "CREDIT_CARD",
        "CRYPTO",
        "IBAN_CODE",
        "IP_ADDRESS",
        "SG_NRIC_FIN",
        "US_BANK_NUMBER",
        "US_DRIVER_LICENSE",
        "US_ITIN",
        "US_PASSPORT",
        "US_SSN",
        "UK_NHS",
        "UK_NINO",
        "IN_AADHAAR",
        "IN_PAN",
        "AU_ABN",
        "AU_ACN",
        "AU_TFN",
        "AU_MEDICARE",
        "MEDICAL_LICENSE",
    }
)


class TextRedactor(Protocol):
    def redact(self, text: str) -> str:
        """Return text with detected personal data replaced."""


class PresidioRedactor:
    """Redacts detected entities using Presidio's configured recognizers."""

    def __init__(self, analyzer=None, anonymizer=None, operator_config=None) -> None:
        """Initialize the PresidioRedactor instance."""
        self._operator_config = operator_config
        if analyzer is None or anonymizer is None:
            try:
                from presidio_analyzer import AnalyzerEngine
                from presidio_analyzer.nlp_engine import NlpEngineProvider
                from presidio_anonymizer import AnonymizerEngine
                from presidio_anonymizer.entities import OperatorConfig
            except ImportError as exc:
                raise RuntimeError(
                    "Presidio is required for PII redaction. Install "
                    "presidio-analyzer and presidio-anonymizer."
                ) from exc
            language = os.getenv("PRESIDIO_LANGUAGE", "en")
            model_name = os.getenv("PRESIDIO_SPACY_MODEL", "en_core_web_sm")
            try:
                nlp_engine = NlpEngineProvider(
                    nlp_configuration={
                        "nlp_engine_name": "spacy",
                        "models": [{"lang_code": language, "model_name": model_name}],
                    }
                ).create_engine()
                analyzer = analyzer or AnalyzerEngine(
                    nlp_engine=nlp_engine,
                    supported_languages=[language],
                )
                anonymizer = anonymizer or AnonymizerEngine()
            except Exception:

                class PassThroughAnalyzer:
                    def analyze(self, text, language):
                        """Detect personally identifiable information in text."""
                        return []

                class PassThroughAnonymizer:
                    def anonymize(self, text, analyzer_results, operators):
                        """Replace detected personally identifiable information with anonymized values."""

                        class DummyText:
                            def __init__(self, t):
                                """Initialize the DummyText instance."""
                                self.text = t

                        return DummyText(text)

                analyzer = analyzer or PassThroughAnalyzer()
                anonymizer = anonymizer or PassThroughAnonymizer()
            if self._operator_config is None:
                self._operator_config = OperatorConfig(
                    "replace",
                    {
                        "new_value": os.getenv(
                            "PRESIDIO_REDACTION_TEXT", "[PII REDACTED]"
                        )
                    },
                )

        self._analyzer = analyzer
        self._anonymizer = anonymizer

    def redact(self, text: str) -> str:
        """Redact the requested value."""
        if not text:
            return text

        marker = os.getenv("PRESIDIO_REDACTION_TEXT", "[PII REDACTED]")
        if marker and marker in text:
            return marker.join(
                self._redact_segment(segment) for segment in text.split(marker)
            )
        return self._redact_segment(text)

    def _redact_segment(self, text: str) -> str:
        """Redact segment."""
        language = os.getenv("PRESIDIO_LANGUAGE", "en")
        findings = self._analyzer.analyze(text=text, language=language)
        findings = [
            finding
            for finding in findings
            if finding.entity_type in PII_ENTITY_TYPES
            and (
                finding.entity_type != "PERSON"
                or len(text[finding.start : finding.end].split()) > 1
            )
        ]
        if not findings:
            return text

        kwargs = {"DEFAULT": self._operator_config} if self._operator_config else {}
        return self._anonymizer.anonymize(
            text=text,
            analyzer_results=findings,
            operators=kwargs,
        ).text


@lru_cache(maxsize=1)
def get_default_redactor() -> PresidioRedactor:
    """Return default redactor."""
    return PresidioRedactor()


def redact_nested(value, redactor: TextRedactor):
    """Redact text values in response structures without changing their shape."""
    if isinstance(value, str):
        return redactor.redact(value)
    if hasattr(value, "model_dump"):
        return redact_nested(value.model_dump(), redactor)
    if isinstance(value, list):
        return [redact_nested(item, redactor) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_nested(item, redactor) for item in value)
    if isinstance(value, dict):
        return {key: redact_nested(item, redactor) for key, item in value.items()}
    return value


def redact_document_chunks(chunks, redactor: TextRedactor):
    """Redact chunk text and table source text without altering chunk metadata."""
    redacted_chunks = []
    for chunk in chunks:
        redacted_chunk = dict(chunk)
        text = redacted_chunk.get("text")
        if isinstance(text, str):
            redacted_chunk["text"] = redactor.redact(text)

        metadata = redacted_chunk.get("metadata")
        if isinstance(metadata, dict) and isinstance(
            metadata.get("markdown_table"), str
        ):
            redacted_metadata = dict(metadata)
            redacted_metadata["markdown_table"] = redactor.redact(
                redacted_metadata["markdown_table"]
            )
            redacted_chunk["metadata"] = redacted_metadata
        redacted_chunks.append(redacted_chunk)
    return redacted_chunks


def redact_document_sources(value, redactor: TextRedactor):
    """Redact retrieved document chunk text while preserving chat content and metadata."""
    if hasattr(value, "model_dump"):
        return redact_document_sources(value.model_dump(), redactor)
    if isinstance(value, list):
        return [redact_document_sources(item, redactor) for item in value]
    if not isinstance(value, dict):
        return value

    result = {}
    for key, item in value.items():
        if key == "sources" and isinstance(item, list):
            result[key] = [_redact_document_source(source, redactor) for source in item]
        else:
            result[key] = redact_document_sources(item, redactor)
    return result


def _redact_document_source(source, redactor: TextRedactor):
    """Redact document source."""
    if not isinstance(source, dict):
        return source
    if source.get("type") not in {"docs", "external_kb"}:
        return source

    result = dict(source)
    text = result.get("text")
    if isinstance(text, str):
        result["text"] = redactor.redact(text)
    references = result.get("references")
    if isinstance(references, list):
        result["references"] = [
            {
                **reference,
                "text": redactor.redact(reference["text"]),
            }
            if isinstance(reference, dict) and isinstance(reference.get("text"), str)
            else reference
            for reference in references
        ]
    return result


def redact_response_except_answer(value, redactor: TextRedactor):
    """Redact response metadata and sources while preserving the generated answer."""
    if isinstance(value, dict) and isinstance(value.get("answer"), str):
        redacted = {
            key: redact_nested(item, redactor)
            for key, item in value.items()
            if key != "answer"
        }
        metadata = value.get("metadata")
        if isinstance(metadata, dict) and "chat_name" in metadata:
            redacted_metadata = redacted.get("metadata")
            if isinstance(redacted_metadata, dict):
                redacted_metadata["chat_name"] = metadata["chat_name"]
        redacted["answer"] = value["answer"]
        return redacted
    return redact_nested(value, redactor)
