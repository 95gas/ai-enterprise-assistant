import asyncio
from types import SimpleNamespace

import pytest

from src.common.document_processing.parser.table import TableHelper
from src.common.document_processing.schemas.schemas import TableDescription


class FakePromptManager:
    def get_prompt(self, _name):
        return SimpleNamespace(format=lambda: "Describe this table.")


class FakeLLMService:
    def __init__(self, result):
        self.result = result

    async def arun(self, **_kwargs):
        return self.result


@pytest.mark.parametrize(
    ("llm_result", "expected"),
    [
        (TableDescription(table_description="Structured description"), "Structured description"),
        ("Plain-text description", "Plain-text description"),
    ],
)
def test_descr_table_accepts_structured_and_text_results(llm_result, expected):
    helper = object.__new__(TableHelper)
    helper.prompt_manager = FakePromptManager()
    helper.llm_doc_service = FakeLLMService(llm_result)

    result = asyncio.run(helper.descr_table("table markdown", object()))

    assert result == expected


def test_descr_table_rejects_unexpected_result_type():
    helper = object.__new__(TableHelper)
    helper.prompt_manager = FakePromptManager()
    helper.llm_doc_service = FakeLLMService(None)

    with pytest.raises(TypeError, match="Expected a TableDescription or string"):
        asyncio.run(helper.descr_table("table markdown", object()))
