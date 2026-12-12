"""Where uploaded files are kept (1.46.0).

With object storage set up (UPLOAD_STORAGE=s3) files go there, as before.
Without it, the file goes into the database row itself. The hosted server's
disk is temporary: every deploy starts from a clean copy, so files written to
it were lost at the next release. In the database they survive deploys and
are included in every backup.

Reading tries, in order: the database copy, object storage, then the old
uploads folder (files from before 1.46.0 on a server that kept its disk).
"""
from __future__ import annotations

from pathlib import Path

from app.models.files import Document
from app.services import object_storage


def save(doc: Document, content: bytes, media_type: str) -> None:
    if object_storage.enabled():
        object_storage.put(doc.path, content, media_type)
    else:
        doc.content_bytes = content


def save_thumb(doc: Document, content: bytes) -> None:
    if object_storage.enabled() and doc.thumb_path:
        object_storage.put(doc.thumb_path, content, "image/jpeg")
    else:
        doc.thumb_bytes = content


def where(doc: Document) -> str:
    if doc.content_bytes is not None or doc.avatar_bytes is not None:
        return "database"
    return "object storage" if object_storage.enabled() else "server disk"


def load(doc: Document, uploads: Path, thumb: bool = False) -> bytes | None:
    """The file's bytes, or None when no copy can be found anywhere."""
    inline = doc.thumb_bytes if thumb else doc.content_bytes
    if inline is None and not thumb and doc.avatar_bytes is not None:
        inline = doc.avatar_bytes
    if inline is not None:
        return inline
    relative = doc.thumb_path if thumb else doc.path
    if not relative:
        return None
    if object_storage.enabled():
        content = object_storage.get(relative)
        if content is not None:
            return content
    full = uploads / relative
    try:
        if full.resolve().is_relative_to(uploads.resolve()) and full.is_file():
            return full.read_bytes()
    except OSError:
        return None
    return None
