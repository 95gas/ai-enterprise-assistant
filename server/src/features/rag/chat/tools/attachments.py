import base64
import binascii
import csv
import hashlib
import io
from dataclasses import dataclass
from pathlib import PurePath

import fitz
import openpyxl
import pytesseract
import xlrd
from PIL import Image

from config.settings import SettingsManager

settings = SettingsManager.get_instance().get_settings()

SUPPORTED_EXTENSIONS = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".html",
    ".css",
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".xlsx",
    ".xls",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
}


@dataclass(frozen=True)
class ChatAttachment:
    filename: str
    content: bytes


@dataclass(frozen=True)
class ExtractedAttachment:
    filename: str
    text: str
    digest: str
    image: Image.Image | None = None


def decode_chat_attachments(payload: object) -> list[ChatAttachment]:
    """Validate uploaded-file metadata and decode its bounded base64 contents."""
    if not isinstance(payload, list):
        raise ValueError("Uploaded files must be provided as a list.")  # noqa: TRY004
    if len(payload) > settings.CHAT_ATTACHMENT_MAX_FILES:
        raise ValueError(
            f"You can attach at most {settings.CHAT_ATTACHMENT_MAX_FILES} files."
        )

    attachments = []
    total_bytes = 0
    filenames = set()
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError(  # noqa: TRY004
                "Each uploaded file must include a filename and content."
            )
        filename = item.get("filename")
        encoded = item.get("content_base64")
        if not isinstance(filename, str) or not isinstance(encoded, str):
            raise ValueError(  # noqa: TRY004
                "Each uploaded file must include a filename and content."
            )
        filename = PurePath(filename).name
        suffix = PurePath(filename).suffix.lower()
        if not filename or suffix not in SUPPORTED_EXTENSIONS:
            raise ValueError(
                f"Unsupported uploaded file type: {filename or 'unknown'}."
            )
        if filename in filenames:
            raise ValueError(f"Duplicate uploaded filename: {filename}.")
        filenames.add(filename)

        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError(
                f"Uploaded file {filename} is not valid base64."
            ) from error
        if not content:
            raise ValueError(f"Uploaded file {filename} is empty.")
        if len(content) > settings.CHAT_ATTACHMENT_MAX_FILE_BYTES:
            raise ValueError(
                f"Uploaded file {filename} exceeds the "
                f"{settings.CHAT_ATTACHMENT_MAX_FILE_BYTES // 1_000_000} MB limit."
            )
        total_bytes += len(content)
        if total_bytes > settings.CHAT_ATTACHMENT_MAX_TOTAL_BYTES:
            raise ValueError("The combined uploaded files exceed the size limit.")
        attachments.append(ChatAttachment(filename=filename, content=content))
    return attachments


def extract_chat_attachment(attachment: ChatAttachment) -> ExtractedAttachment:
    """Extract text or image content from a supported chat attachment."""
    suffix = PurePath(attachment.filename).suffix.lower()
    digest = hashlib.sha256(attachment.content).hexdigest()

    if suffix in {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".html",
        ".css",
        ".txt",
        ".md",
        ".csv",
    }:
        text = attachment.content.decode("utf-8-sig")
        if suffix == ".csv":
            rows = csv.reader(io.StringIO(text))
            text = "\n".join(" | ".join(row) for row in rows)
        return ExtractedAttachment(attachment.filename, text, digest)

    if suffix == ".xlsx":
        workbook = openpyxl.load_workbook(
            io.BytesIO(attachment.content), read_only=True, data_only=True
        )
        sheets = []
        for sheet in workbook.worksheets:
            rows = [
                " | ".join("" if value is None else str(value) for value in row)
                for row in sheet.iter_rows(values_only=True)
            ]
            sheets.append(f"Sheet: {sheet.title}\n" + "\n".join(rows))
        return ExtractedAttachment(attachment.filename, "\n\n".join(sheets), digest)

    if suffix == ".xls":
        workbook = xlrd.open_workbook(file_contents=attachment.content)
        sheets = []
        for sheet in workbook.sheets():
            rows = [
                " | ".join(str(value) for value in sheet.row_values(row_index))
                for row_index in range(sheet.nrows)
            ]
            sheets.append(f"Sheet: {sheet.name}\n" + "\n".join(rows))
        return ExtractedAttachment(attachment.filename, "\n\n".join(sheets), digest)

    if suffix == ".pdf":
        document = fitz.open(stream=attachment.content, filetype="pdf")
        if document.page_count > settings.CHAT_ATTACHMENT_MAX_PDF_PAGES:
            raise ValueError(
                f"PDF {attachment.filename} exceeds the "
                f"{settings.CHAT_ATTACHMENT_MAX_PDF_PAGES}-page limit."
            )
        pages = []
        for index, page in enumerate(document):
            page_text = page.get_text().strip()
            if not page_text:
                pixmap = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5))
                page_image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                page_text = pytesseract.image_to_string(page_image).strip()
            pages.append(f"Page {index + 1}\n{page_text}")
        return ExtractedAttachment(attachment.filename, "\n\n".join(pages), digest)

    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        image = Image.open(io.BytesIO(attachment.content))
        image.load()
        if image.width * image.height > 25_000_000:
            raise ValueError(f"Image {attachment.filename} exceeds the pixel limit.")
        return ExtractedAttachment(
            attachment.filename, "Image attached for visual analysis.", digest, image
        )

    raise ValueError(f"Unsupported uploaded file type: {attachment.filename}.")


def code_workspace_from_attachments(
    attachments: list[ChatAttachment],
) -> dict[str, str]:
    """Return supported text-code attachments as sandbox workspace files."""
    supported_code_extensions = {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".html",
        ".css",
    }
    return {
        attachment.filename: attachment.content.decode("utf-8-sig")
        for attachment in attachments
        if PurePath(attachment.filename).suffix.lower() in supported_code_extensions
    }
