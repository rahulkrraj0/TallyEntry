"""Safe file intake and storage for the Document Center.

The client's filename is only ever shown back to the client; on disk the file has a generated name. Content is checked against
magic bytes (the extension alone proves nothing), size is capped while streaming, and the SHA-256 is computed on the fly.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.core.config import get_settings


class DocumentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass(frozen=True)
class KindRule:
    extensions: dict[str, str]          # extension -> content type
    magic: dict[str, tuple[bytes, ...]]  # extension -> accepted leading bytes (empty tuple = text file, no NUL bytes allowed)


_IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_MAGIC = {
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
    ".xlsx": (b"PK\x03\x04",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"PK\x03\x04", b"<html", b"<!doctype html"),
    ".csv": (),
}

RULES: dict[str, KindRule] = {
    "pdf": KindRule({".pdf": "application/pdf"}, _MAGIC),
    "invoice": KindRule(
        {
            ".pdf": "application/pdf",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".xls": "application/vnd.ms-excel",
            ".csv": "text/csv",
            **_IMAGES,
        },
        _MAGIC,
    ),
    "xml": KindRule({".xml": "application/xml"}, {".xml": ()}),
    "excel": KindRule(
        {
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".xls": "application/vnd.ms-excel",
            ".csv": "text/csv",
        },
        {".xlsx": _MAGIC[".xlsx"], ".xls": _MAGIC[".xls"], ".csv": ()},
    ),
}
INFER = {
    ".pdf": "pdf", ".xml": "xml", ".xlsx": "excel", ".xls": "excel", ".csv": "excel",
    ".png": "invoice", ".jpg": "invoice", ".jpeg": "invoice", ".webp": "invoice",
}
UPLOAD_KINDS = tuple(RULES)

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_filename(name: str | None) -> str:
    base = Path((name or "").replace("\\", "/")).name
    base = _CONTROL.sub("", base).strip()[:255]
    return base or "document"


def directory() -> Path:
    d = Path(get_settings().documents_dir)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def path_for(storage_name: str) -> Path:
    # storage_name is always one we generated (hex + extension); refuse anything else defensively.
    if not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{1,5}", storage_name):
        raise DocumentError(500, "Invalid stored file name")
    return directory() / storage_name


def _looks_like_text(head: bytes, ext: str) -> bool:
    if ext == ".xml" and (head.startswith((b"\xff\xfe", b"\xfe\xff"))):
        return True                        # UTF-16 (Tally's default export encoding) legitimately contains NUL bytes
    return b"\x00" not in head


@dataclass(frozen=True)
class Stored:
    kind: str
    filename: str
    content_type: str
    size: int
    sha256: str
    storage_name: str


async def save_upload(upload: UploadFile, kind: str | None) -> Stored:
    settings = get_settings()
    filename = clean_filename(upload.filename)
    ext = Path(filename).suffix.lower()
    kind = kind or INFER.get(ext)
    if kind is None:
        raise DocumentError(415, f"Cannot tell what kind of document '{ext or filename}' is. Upload a PDF, image, XML, XLSX or CSV file.")
    rule = RULES.get(kind)
    if rule is None:
        raise DocumentError(422, f"Unknown document kind '{kind}'. Use one of: {', '.join(UPLOAD_KINDS)}.")
    if ext not in rule.extensions:
        raise DocumentError(415, f"A {kind} document must be one of: {', '.join(sorted(rule.extensions))} (got '{ext or 'no extension'}').")

    storage_name = f"{uuid.uuid4().hex}{ext}"
    dest = directory() / storage_name
    sha, size, head = hashlib.sha256(), 0, b""
    try:
        with open(dest, "xb") as fh:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > settings.documents_max_upload_bytes:
                    raise DocumentError(413, f"File exceeds the {settings.documents_max_upload_bytes // (1024 * 1024)} MB upload limit.")
                if not head:
                    head = chunk[:4096]
                sha.update(chunk)
                fh.write(chunk)
        if size == 0:
            raise DocumentError(422, "The uploaded file is empty.")
        signatures = rule.magic[ext]
        if signatures and not any(head.startswith(sig) for sig in signatures):
            raise DocumentError(415, f"The file content does not look like a {ext} file.")
        if ext == ".webp" and head[8:12] != b"WEBP":
            raise DocumentError(415, "The file content does not look like a .webp file.")
        if not signatures and not _looks_like_text(head, ext):
            raise DocumentError(415, f"The file content does not look like a {ext} file.")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return Stored(kind, filename, rule.extensions[ext], size, sha.hexdigest(), storage_name)


def write_bytes(data: bytes, ext: str) -> tuple[str, str]:
    """Store generated content (an export). Returns (storage_name, sha256)."""
    storage_name = f"{uuid.uuid4().hex}{ext}"
    (directory() / storage_name).write_bytes(data)
    return storage_name, hashlib.sha256(data).hexdigest()


def delete_file(storage_name: str) -> None:
    try:
        path_for(storage_name).unlink(missing_ok=True)
    except DocumentError:
        pass
