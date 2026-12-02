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


class FakeLogger:
    def info(self, _message):
        pass

    def warning(self, _message):
        pass


class FakeTokenizer:
    @staticmethod
    def count(_text):
        return 1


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


@pytest.mark.parametrize(
    ("split", "expected_text"),
    [(False, "table markdown"), (True, "split table")],
)
def test_process_single_table_falls_back_when_description_is_empty(
    tmp_path, monkeypatch, split, expected_text
):
    helper = object.__new__(TableHelper)
    helper.logger = FakeLogger()
    helper.tokenizer = FakeTokenizer()
    helper._is_small_table = lambda _table: False
    helper.need_split = lambda *_args, **_kwargs: split
    helper.split_table = lambda *_args, **_kwargs: ["split table"]

    async def empty_description(*_args, **_kwargs):
        return ""

    helper.descr_table = empty_description

    result = asyncio.run(
        helper.process_single_table(
            table_data=(
                0,
                {
                    "text": "",
                    "metadata": {
                        "markdown_table": "table markdown",
                        "chunk_number": 1,
                    },
                },
            ),
            filename="workbook.xlsx",
            cache_dir=str(tmp_path),
            header_rows=10,
            max_token_table=4096,
            main_llm=object(),
            helper_llm=object(),
        )
    )

    assert result[0]["text"] == expected_text
