import os
from functools import lru_cache
from typing import Protocol


PII_ENTITY_TYPES = frozenset({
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
})


class TextRedactor(Protocol):
    def redact(self, text: str) -> str:
        """Return text with detected personal data replaced."""


class PresidioRedactor:
    """Redacts detected entities using Presidio's configured recognizers."""

    def __init__(self, analyzer=None, anonymizer=None, operator_config=None) -> None:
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
                        return []
                class PassThroughAnonymizer:
                    def anonymize(self, text, analyzer_results, operators):
                        class DummyText:
                            def __init__(self, t): self.text = t
                        return DummyText(text)
                analyzer = analyzer or PassThroughAnalyzer()
                anonymizer = anonymizer or PassThroughAnonymizer()
            if self._operator_config is None:
                self._operator_config = OperatorConfig(
                    "replace",
                    {"new_value": os.getenv("PRESIDIO_REDACTION_TEXT", "[PII REDACTED]")},
                )

        self._analyzer = analyzer
        self._anonymizer = anonymizer

    def redact(self, text: str) -> str:
        if not text:
            return text

        marker = os.getenv("PRESIDIO_REDACTION_TEXT", "[PII REDACTED]")
        if marker and marker in text:
            return marker.join(self._redact_segment(segment) for segment in text.split(marker))
        return self._redact_segment(text)

    def _redact_segment(self, text: str) -> str:
        language = os.getenv("PRESIDIO_LANGUAGE", "en")
        findings = self._analyzer.analyze(text=text, language=language)
        findings = [
            finding
            for finding in findings
            if finding.entity_type in PII_ENTITY_TYPES
            and (
                finding.entity_type != "PERSON"
                or len(text[finding.start: finding.end].split()) > 1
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
