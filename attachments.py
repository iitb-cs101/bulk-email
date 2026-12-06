"""Safe, in-memory attachment handling for bulk email campaigns."""
from __future__ import annotations

import io
import mimetypes
import os
import re
import tarfile
import zipfile
from pathlib import PurePosixPath


MAX_ARCHIVE_FILES = int(os.getenv("MAX_ARCHIVE_FILES", "2000"))
MAX_MEMBER_BYTES = int(os.getenv("MAX_ATTACHMENT_FILE_BYTES", str(25 * 1024 * 1024)))
MAX_TOTAL_BYTES = int(os.getenv("MAX_ATTACHMENT_TOTAL_BYTES", str(200 * 1024 * 1024)))


def safe_filename(name: str) -> str:
    """Return a safe display filename; never use archive paths on disk."""
    name = str(name or "").replace("\\", "/")
    name = PurePosixPath(name).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    if not name or name in {".", ".."}:
        raise ValueError("An attachment has an invalid filename.")
    return name[:240]


def _read_limited(stream, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"An attachment exceeds the {limit // (1024 * 1024)} MB per-file limit.")
    return data


def unpack_archive(filename: str, content: bytes) -> list[dict]:
    """Read supported archives without extracting paths to disk."""
    items: list[dict] = []
    total = 0
    buffer = io.BytesIO(content)

    if zipfile.is_zipfile(buffer):
        buffer.seek(0)
        try:
            with zipfile.ZipFile(buffer) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    # Reject symlinks and unsafe/empty paths.
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        continue
                    name = safe_filename(info.filename)
                    if info.flag_bits & 0x1:
                        raise ValueError(f"Encrypted ZIP member is not supported: {name}")
                    if info.file_size > MAX_MEMBER_BYTES:
                        raise ValueError(f"{name} exceeds the per-file attachment limit.")
                    with archive.open(info, "r") as member:
                        data = _read_limited(member, MAX_MEMBER_BYTES)
                    if not data:
                        # Empty files are valid attachments; keep them.
                        pass
                    total += len(data)
                    if total > MAX_TOTAL_BYTES:
                        raise ValueError("The expanded archive exceeds the total attachment limit.")
                    items.append({"filename": name, "content": data})
                    if len(items) > MAX_ARCHIVE_FILES:
                        raise ValueError(f"Archive contains more than {MAX_ARCHIVE_FILES} files.")
        except zipfile.BadZipFile as exc:
            raise ValueError("The ZIP archive is damaged or invalid.") from exc
        return items

    buffer.seek(0)
    try:
        if tarfile.is_tarfile(buffer):
            buffer.seek(0)
            with tarfile.open(fileobj=buffer, mode="r:*") as archive:
                for member in archive:
                    if not member.isfile():
                        continue  # Skip directories, symlinks, hardlinks and special files.
                    name = safe_filename(member.name)
                    if member.size > MAX_MEMBER_BYTES:
                        raise ValueError(f"{name} exceeds the per-file attachment limit.")
                    stream = archive.extractfile(member)
                    if stream is None:
                        continue
                    data = _read_limited(stream, MAX_MEMBER_BYTES)
                    total += len(data)
                    if total > MAX_TOTAL_BYTES:
                        raise ValueError("The expanded archive exceeds the total attachment limit.")
                    items.append({"filename": name, "content": data})
                    if len(items) > MAX_ARCHIVE_FILES:
                        raise ValueError(f"Archive contains more than {MAX_ARCHIVE_FILES} files.")
            return items
    except (tarfile.TarError, OSError) as exc:
        raise ValueError("The TAR archive is damaged or invalid.") from exc

    raise ValueError(
        f"{filename} is not a supported archive. Supported formats: ZIP, TAR, TAR.GZ, TGZ, TAR.BZ2, TBZ2, TAR.XZ and TXZ."
    )


def attachment_record(filename: str, content: bytes) -> dict:
    filename = safe_filename(filename)
    if len(content) > MAX_MEMBER_BYTES:
        raise ValueError(f"{filename} exceeds the per-file attachment limit.")
    mime_type, _ = mimetypes.guess_type(filename)
    if not mime_type:
        mime_type = "application/octet-stream"
    maintype, subtype = mime_type.split("/", 1)
    return {
        "filename": filename,
        "content": content,
        "maintype": maintype,
        "subtype": subtype,
        "size": len(content),
    }


def build_mapping(rows: list[dict], identifier_column: str, files: list[dict]) -> dict:
    """Match archive members by exact filename stem to a recipient identifier."""
    if not identifier_column:
        raise ValueError("Select the recipient identifier column.")

    recipients: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        identifier = str(row.get(identifier_column, "")).strip()
        if identifier:
            recipients.setdefault(identifier.casefold(), []).append(index)

    mapping: dict[int, list[dict]] = {i: [] for i in range(len(rows))}
    unmatched = []
    ambiguous = []
    for item in files:
        stem = os.path.splitext(item["filename"])[0].strip().casefold()
        matches = recipients.get(stem, [])
        if len(matches) == 1:
            mapping[matches[0]].append(item)
        elif len(matches) > 1:
            ambiguous.append({"filename": item["filename"], "identifier": stem, "rows": [i + 2 for i in matches]})
        else:
            unmatched.append(item["filename"])

    return {"mapping": mapping, "unmatched": unmatched, "ambiguous": ambiguous}
