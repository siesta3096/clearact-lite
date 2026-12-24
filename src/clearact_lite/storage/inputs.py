"""Local file references from the direct user turn. No discovery or directory grants."""

import re
from pathlib import Path

from clearact_lite.storage.snapshots import workspace_path

# A quoted name has explicit boundaries, including spaces. Never split a quoted path into shorter grants.
_REFERENCE = re.compile(
    r'''"([^"\r\n]+)"|'([^'\r\n]+)'|`([^`\r\n]+)`|“([^”\r\n]+)”|‘([^’\r\n]+)’'''
    r'''|(?<![A-Za-z0-9:./\\])((?:[A-Za-z]:[\\/]|/(?!/))[^\s"'“”‘’`<>|，。；！？,;]+)'''
)


def named_files(prompt: str) -> tuple[Path, ...]:
    names = {}
    for match in _REFERENCE.finditer(prompt):
        value = next(part for part in match.groups() if part is not None)
        path = Path(value)
        if path.is_absolute() and not value.startswith(("\\", "//")) and "\x00" not in value:
            names[path] = None
    return tuple(names)


def read_path(workspace: Path, value: str, inputs: tuple[Path, ...]) -> Path:
    """Only file_read and document_read use this resolver. All writes still use workspace_path."""
    path = Path(value)
    if path.drive.startswith("\\") or value.startswith("//"):
        raise ValueError("Use a local file or upload a copy")
    if not path.is_absolute() or path.is_relative_to(workspace):
        return workspace_path(workspace, value)
    if path not in inputs:
        raise ValueError("External read requires the exact absolute file path in this user turn or an upload")
    parts = [part.casefold() for part in path.parts[1:]]
    if (
        ".." in parts or ".clearact" in parts or path.name.casefold() in {".env", "clearact.json"}
        or any(":" in part or part.endswith((" ", ".")) for part in parts)
        or path.is_reserved() or path.resolve() != path
    ):
        raise ValueError("External input must be a direct local file outside private runtime data")
    if not path.is_file():
        raise FileNotFoundError(
            f"No regular file at the exact path {path}. Only this file was granted. "
            "The parent directory cannot be listed. Ask the user for the correct path or upload."
        )
    return path
