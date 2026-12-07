from src.shared.connectors.s3.manager import S3DBManager


class FakeBucket:
    name = "shared"

    def __init__(self):
        self.uploads = []

    def upload_fileobj(self, file_obj, key, ExtraArgs):
        self.uploads.append((key, file_obj.read(), ExtraArgs))


def test_upload_original_uses_stable_document_key_and_content_type():
    manager = S3DBManager.__new__(S3DBManager)
    manager.shared_bucket = FakeBucket()

    key = manager.upload_original(
        filename="report.pdf",
        content=b"document bytes",
        s3_bucket="shared",
        s3_path="Common/Policies",
        content_type="application/pdf",
    )

    assert key == "Common/Policies/original/report.pdf"
    assert manager.shared_bucket.uploads == [
        (
            "Common/Policies/original/report.pdf",
            b"document bytes",
            {"ContentType": "application/pdf"},
        )
    ]


def test_upload_markdowns_returns_durable_page_keys():
    manager = S3DBManager.__new__(S3DBManager)
    manager.shared_bucket = FakeBucket()

    pages = manager.upload_markdowns(
        filename="report.pdf",
        markdowns=[
            {
                "page_name": "report_page1.md",
                "page_content": "page body",
                "metadata": {},
            }
        ],
        s3_bucket="shared",
        s3_path="Common/Policies",
    )

    assert pages[0]["metadata"]["s3_page"] == "report_page1.md"
    assert manager.shared_bucket.uploads[0][0] == (
        "Common/Policies/report.pdf/markdown/report_page1.md"
    )
