"""Staged, front-picture-only writes for verified local tracks."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image
from mutagen.id3 import ID3
from mutagen.flac import FLAC, Picture

from .splined_audio_integrity import assert_artwork_only


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_front(path, data):
    pictures = (ID3(path).getall("APIC") if path.suffix.lower() == ".mp3"
                else FLAC(path).pictures)
    if [p.data for p in pictures if int(p.type) == 3] != [data]:
        raise ValueError("Front picture did not verify")


def _replace_id3_front(path: Path, data: bytes, mime: str) -> None:
    """Replace only the front APIC frame, preserving other ID3v2 bytes.

    Mutagen's full ID3.save() serializes *every* frame and previously forced
    v2.4 multi-value fields into slash-packed v2.3. No full tag writer is
    permitted for a picture-only operation.
    """
    content = path.read_bytes()

    def synchsafe_size(raw: bytes) -> int:
        if len(raw) != 4 or any(byte & 0x80 for byte in raw):
            raise ValueError("Invalid ID3v2 synchsafe size")
        return (
            (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]
        )

    def encode_synchsafe(value: int) -> bytes:
        if value < 0 or value > 0x0FFFFFFF:
            raise ValueError("ID3 tag is too large")
        return bytes((
            (value >> 21) & 0x7F, (value >> 14) & 0x7F,
            (value >> 7) & 0x7F, value & 0x7F,
        ))

    if content.startswith(b"ID3"):
        if len(content) < 10:
            raise ValueError("Truncated original ID3v2 header")
        version, revision, flags = content[3:6]
        if version not in (3, 4):
            raise ValueError(
                f"ID3v2.{version} cannot be safely edited without conversion"
            )
        if flags:
            raise ValueError(
                "ID3 unsynchronization/extended-header/footer requires "
                "a verified lossless writer; original audio was not changed"
            )
        original_size = synchsafe_size(content[6:10])
        if 10 + original_size > len(content):
            raise ValueError("Invalid original ID3v2 tag size")
        tag_bytes = content[10:10 + original_size]
        audio_bytes = content[10 + original_size:]
    else:
        version, revision, flags = 4, 0, 0
        tag_bytes, audio_bytes = b"", content

    preserved = bytearray()
    cursor = 0
    while cursor + 10 <= len(tag_bytes):
        header = tag_bytes[cursor:cursor + 10]
        if header == b"\0" * 10:
            break
        frame_id = header[:4]
        if not all(
            65 <= char <= 90 or 48 <= char <= 57 for char in frame_id
        ):
            raise ValueError("Unsafe or malformed original ID3 frame")
        frame_length = (
            synchsafe_size(header[4:8])
            if version == 4 else int.from_bytes(header[4:8], "big")
        )
        frame_end = cursor + 10 + frame_length
        if frame_length == 0 or frame_end > len(tag_bytes):
            raise ValueError("Invalid original ID3 frame length")
        original_frame = tag_bytes[cursor:frame_end]
        is_front = False
        if frame_id == b"APIC":
            if header[8:10] != b"\0\0":
                raise ValueError("Unsupported protected APIC flags")
            payload = original_frame[10:]
            mime_end = payload.find(b"\0", 1)
            if mime_end < 0 or mime_end + 1 >= len(payload):
                raise ValueError("Malformed existing APIC frame")
            is_front = payload[mime_end + 1] == 3
        if not is_front:
            preserved.extend(original_frame)
        cursor = frame_end
    if any(byte != 0 for byte in tag_bytes[cursor:]):
        raise ValueError("Invalid ID3 frame padding or trailing data")

    # The APIC description is Latin-1 for v2.3, UTF-8 for v2.4.
    # This adds only the approved front picture; every other frame remains
    # *byte-identical* to its original representation and ordering.
    text_encoding = 0 if version == 3 else 3
    picture_body = (
        bytes([text_encoding]) + mime.encode("ascii") + b"\0"
        + b"\x03Cover\0" + data
    )
    frame_size = (
        len(picture_body).to_bytes(4, "big")
        if version == 3 else encode_synchsafe(len(picture_body))
    )
    preserved.extend(b"APIC" + frame_size + b"\0\0" + picture_body)
    tag_size = len(preserved)
    header = b"ID3" + bytes((version, revision, flags))
    header += encode_synchsafe(tag_size)
    path.write_bytes(header + preserved + audio_bytes)


def _replace_flac_front(
    path: Path,
    data: bytes,
    mime: str,
    info: dict[str, Any],
) -> None:
    audio = FLAC(path)
    preserved = [
        value for value in audio.pictures
        if int(getattr(value, "type", 0) or 0) != 3
    ]
    picture = Picture()
    picture.type = 3
    picture.mime = mime
    picture.desc = "Cover"
    picture.width = int(info.get("width", 0) or 0)
    picture.height = int(info.get("height", 0) or 0)
    picture.depth = 24
    picture.data = data
    audio.clear_pictures()
    for value in preserved:
        audio.add_picture(value)
    audio.add_picture(picture)
    audio.save()


def replace_embedded_artwork(
    track_path: Path,
    data: bytes,
    image_format: str,
    info: dict[str, Any],
    *, expected=None,
) -> None:
    """Mutate a staged copy and atomically replace the complete audio file."""
    path = Path(track_path)
    original = digest(path)
    if expected is not None and original != expected:
        raise ValueError('Review changed before writing')
    with Image.open(BytesIO(data)) as image:
        if (image.format != {"png":"PNG", "jpg":"JPEG", "jpeg":"JPEG"}.get(image_format)
                or image.size != (info["width"], info["height"])):
            raise ValueError("Unexpected artwork format or size")
        image.load()
    suffix = path.suffix.casefold()
    descriptor, staged_name = tempfile.mkstemp(
        prefix=f".{path.name}.splined-",
        suffix=suffix,
        dir=path.parent,
    )
    os.close(descriptor)
    staged = Path(staged_name)
    mime = "image/png" if image_format == "png" else "image/jpeg"
    try:
        # NAS/CIFS/FUSE libraries can allow file replacement while rejecting
        # chmod/utime operations.  copy2() makes those metadata calls part of
        # the copy and turns an otherwise valid artwork write into EPERM.
        # Copy the complete audio bytes first, then preserve the source mode
        # only when the mounted filesystem supports it.
        shutil.copyfile(path, staged)
        try:
            shutil.copymode(path, staged)
        except OSError:
            pass
        if suffix == ".mp3":
            _replace_id3_front(staged, data, mime)
        elif suffix == ".flac":
            _replace_flac_front(staged, data, mime, info)
        else:
            raise ValueError(f"unsupported embedded-artwork format: {suffix}")
        # Compare source and staged metadata/stream before publication. Any
        # changed ID3 version, Artist/MB/custom frame, non-front image, or
        # altered audio leaves the original source file untouched.
        assert_artwork_only(path, staged)
        verify_front(staged, data)
        result = digest(staged)
        # Windows, SMB, and antivirus readers can briefly retain a handle after
        # preview/readback. The staged audio is already complete at this point,
        # so retry only the atomic publication step; never rewrite the source in
        # place or weaken the verified-copy behavior.
        for attempt in range(12):
            try:
                if digest(path) != original:
                    raise ValueError("The track changed during preparation")
                os.replace(staged, path)
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(min(0.05 * (2**attempt), 0.4))
        if digest(path) != result:
            raise ValueError("Published track did not verify")
        verify_front(path, data)
    finally:
        staged.unlink(missing_ok=True)
