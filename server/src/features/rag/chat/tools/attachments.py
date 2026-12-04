import base64
import binascii
import hashlib
import io
from dataclasses import dataclass
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory

from attachments import AttachmentsError, att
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
class ExtractedAttachment:
    filename: str
    text: str
    digest: str
    image: Image.Image | None = None


@dataclass(frozen=True)
class ChatAttachment:
    filename: str
    content: bytes
    extracted: ExtractedAttachment | None = None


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
        filename = PurePath(filename.replace("\\", "/")).name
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
    """Extract text or image content with the attachments library."""
    if attachment.extracted is not None:
        return attachment.extracted

    suffix = PurePath(attachment.filename).suffix.lower()
    digest = hashlib.sha256(attachment.content).hexdigest()
    options = {}
    if suffix == ".pdf":
        options = {
            "max_pages": settings.CHAT_ATTACHMENT_MAX_PDF_PAGES,
            "ocr": "auto",
        }

    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        try:
            with Image.open(io.BytesIO(attachment.content)) as source_image:
                if source_image.width * source_image.height > 25_000_000:
                    raise ValueError(
                        f"Image {attachment.filename} exceeds the pixel limit."
                    )
        except ValueError:
            raise
        except Exception as error:
            raise ValueError(
                f"Could not inspect uploaded image {attachment.filename}."
            ) from error

    try:
        with TemporaryDirectory(prefix="chat-attachment-") as temporary_directory:
            source_path = Path(temporary_directory) / attachment.filename
            source_path.write_bytes(attachment.content)
            artifacts = att(source_path, prefer="local-only", **options)
            if suffix == ".csv" and artifacts.errors:
                # attachments 1.1.0's CSV processor passes sys.maxsize to
                # csv.field_size_limit(), which overflows Windows' C long.
                # CSV is still plain text, so use the library's text processor
                # on that platform rather than making a valid upload fail.
                text_path = source_path.with_suffix(".txt")
                text_path.write_bytes(attachment.content)
                artifacts = att(text_path, prefer="local-only")
        artifacts.raise_for_errors()
    except AttachmentsError as error:
        raise ValueError(f"Could not extract {attachment.filename}: {error}") from error

    for artifact in artifacts:
        extra = (artifact.get("meta") or {}).get("extra") or {}
        page_count = extra.get("pages")
        if (
            suffix == ".pdf"
            and isinstance(page_count, int)
            and page_count > settings.CHAT_ATTACHMENT_MAX_PDF_PAGES
        ):
            raise ValueError(
                f"PDF {attachment.filename} exceeds the "
                f"{settings.CHAT_ATTACHMENT_MAX_PDF_PAGES}-page limit."
            )

    text = "\n\n".join(
        artifact.get("text", "").strip()
        for artifact in artifacts
        if artifact.get("text", "").strip()
    )
    image = None
    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        image_items = artifacts.images
        image_bytes = image_items[0].get("bytes") if image_items else None
        if image_bytes:
            with Image.open(io.BytesIO(image_bytes)) as processed_image:
                processed_image.load()
                image = processed_image.copy()
        else:
            with Image.open(io.BytesIO(attachment.content)) as source_image:
                source_image.load()
                image = source_image.copy()
        if not text:
            text = "Image attached for visual analysis."

    return ExtractedAttachment(attachment.filename, text, digest, image)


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
        attachment.filename: extract_chat_attachment(attachment).text
        for attachment in attachments
        if PurePath(attachment.filename).suffix.lower() in supported_code_extensions
    }
