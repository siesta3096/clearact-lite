"""Immutable window captures, addressed by their content rather than a model-supplied path."""

import re
from pathlib import Path

from clearact_lite.core.contracts import ImageReference
from clearact_lite.storage.snapshots import atomic_write, digest

MAX_CAPTURE_BYTES = 8 * 1024 * 1024


def _capture_path(workspace: Path, sha256: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError("Invalid window capture reference")
    directory = workspace.resolve() / ".clearact" / "desktop"
    path = directory / f"{sha256}.png"
    if path.resolve() != path:
        raise ValueError("Invalid window capture location")
    return path


def save_capture(workspace: Path, png: bytes, size: tuple[int, int]) -> ImageReference:
    if len(png) > MAX_CAPTURE_BYTES:
        raise ValueError("Window capture is too large")
    reference = ImageReference(digest(png), *size)
    path = _capture_path(workspace, reference.sha256)
    if not path.exists() or path.stat().st_size != len(png) or digest(path.read_bytes()) != reference.sha256:
        atomic_write(path, png)
    return reference


def read_capture(workspace: Path, reference: ImageReference) -> bytes:
    with _capture_path(workspace, reference.sha256).open("rb") as source:
        data = source.read(MAX_CAPTURE_BYTES + 1)
    if len(data) > MAX_CAPTURE_BYTES or digest(data) != reference.sha256:
        raise ValueError("Window capture changed since it was recorded")
    return data
