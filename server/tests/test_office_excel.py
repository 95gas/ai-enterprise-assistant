import asyncio

import pandas as pd

from src.services.md_maker.services.parser.office import OfficeHelper


class FakeLogger:
    def time(self, _message):
        """Record a timing message for the test."""
        pass

    def info(self, _message):
        """Record an informational message for the test."""
        pass

    def error(self, _message):
        """Record an error message for the test."""
        pass


class FakeTableManager:
    @staticmethod
    def normalize_pandas_header(markdown, _dataframe):
        """Normalize pandas header for the test."""
        return markdown


def test_get_markdown_excel_skips_empty_sheets(tmp_path):
    """Test that get markdown excel skips empty sheets."""
    workbook_path = tmp_path / "workbook.xlsx"
    with pd.ExcelWriter(workbook_path, engine="openpyxl") as writer:
        pd.DataFrame([[0, "kept"]]).to_excel(
            writer, sheet_name="Populated", header=False, index=False
        )
        for sheet_name in ("Accommodations", "Restaurants", "Attractions"):
            pd.DataFrame().to_excel(writer, sheet_name=sheet_name)

    helper = object.__new__(OfficeHelper)
    helper.cache_dir = tmp_path
    helper.logger = FakeLogger()
    helper.table_manager = FakeTableManager()

    results = asyncio.run(
        helper.get_markdown_excel(str(workbook_path), workbook_path.name)
    )

    assert len(results) == 1
    assert results[0]["metadata"]["page_number"] == "Populated"
    assert "kept" in results[0]["page_content"]
