"""Confined UTF-8 filesystem operations."""

from __future__ import annotations

import difflib
import os
from pathlib import Path
import shutil
import stat
import tempfile

from forge.errors import ToolError
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue
from forge.tools.schema import object_schema
from forge.tools.types import PathRule, ToolContext, ToolResult, ToolSpec


_PATH: JsonObject = {"type": "string", "minLength": 1}
_DEFAULT_PATH: JsonObject = {**_PATH, "default": "."}
_CONTENT: JsonObject = {"type": "string"}
_ENCODING: JsonObject = {"type": "string", "minLength": 1, "default": "utf-8"}
_PARENTS: JsonObject = {"type": "boolean", "default": True}


def _path(
    context: ToolContext,
    args: JsonObject,
    *,
    for_write: bool = False,
    allow_root: bool = True,
    entry: bool = False,
) -> Path:
    return context.jail.resolve(
        str(args["path"]), for_write=for_write, allow_root=allow_root, entry=entry
    )


def _read_text(path: Path, encoding: str) -> str:
    if not path.is_file():
        raise ToolError(f"Text path is not a regular file: {path}")
    with path.open("r", encoding=encoding, newline="") as handle:
        return handle.read()


def _atomic_text(path: Path, text: str, encoding: str, *, parents: bool = False) -> None:
    if parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not path.is_file():
        raise ToolError(f"Cannot write text to non-file path: {path}")
    existing_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if existing_mode is not None:
            temporary.chmod(existing_mode)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _diff(path: Path, previous: str, updated: str) -> str:
    changes = list(
        difflib.unified_diff(
            previous.splitlines(),
            updated.splitlines(),
            fromfile=f"before: {path}",
            tofile=f"after: {path}",
            lineterm="",
        )
    )
    if not changes and previous != updated:
        return "Only line endings changed. Exact replacement text is shown in the arguments."
    return "\n".join(changes) if changes else "No text changes."


def list_directory(context: ToolContext, args: JsonObject) -> ToolResult:
    directory = _path(context, args)
    entries: list[JsonValue] = []
    for item in sorted(directory.iterdir(), key=lambda value: (value.name.casefold(), value.name)):
        metadata = item.lstat()
        kind = "other"
        if stat.S_ISLNK(metadata.st_mode):
            kind = "symlink"
        elif stat.S_ISDIR(metadata.st_mode):
            kind = "directory"
        elif stat.S_ISREG(metadata.st_mode):
            kind = "file"
        entries.append(
            {
                "name": item.name,
                "path": str(item),
                "kind": kind,
                "size_bytes": metadata.st_size if kind == "file" else None,
            }
        )
    return ToolResult.success({"path": str(directory), "entries": entries})


def read_file(context: ToolContext, args: JsonObject) -> ToolResult:
    path = _path(context, args)
    content = _read_text(path, str(args["encoding"]))
    return ToolResult.success({"path": str(path), "content": content})


def _write_preview(context: ToolContext, args: JsonObject) -> str:
    path = _path(context, args, for_write=True, allow_root=False)
    try:
        previous = _read_text(path, str(args["encoding"])) if path.exists() else ""
    except UnicodeError:
        return "Existing file is not decodable with the selected encoding. Replacement text is shown in the arguments."
    return _diff(path, previous, str(args["content"]))


def write_file(context: ToolContext, args: JsonObject) -> ToolResult:
    path = _path(context, args, for_write=True, allow_root=False)
    content = str(args["content"])
    _atomic_text(path, content, str(args["encoding"]), parents=bool(args["parents"]))
    return ToolResult.success({"path": str(path), "characters_written": len(content)})


def _append_preview(context: ToolContext, args: JsonObject) -> str:
    path = _path(context, args, for_write=True, allow_root=False)
    previous = _read_text(path, str(args["encoding"])) if path.exists() else ""
    return _diff(path, previous, previous + str(args["content"]))


def append_file(context: ToolContext, args: JsonObject) -> ToolResult:
    path = _path(context, args, for_write=True, allow_root=False)
    encoding = str(args["encoding"])
    content = str(args["content"])
    previous = _read_text(path, encoding) if path.exists() else ""
    _atomic_text(path, previous + content, encoding, parents=bool(args["parents"]))
    return ToolResult.success({"path": str(path), "characters_appended": len(content)})


def _patch_content(path: Path, args: JsonObject) -> tuple[str, str, int]:
    previous = _read_text(path, str(args["encoding"]))
    find = str(args["find"])
    expected = args["count"]
    found = previous.count(find)
    if found != expected:
        raise ToolError(f"Patch expected {expected} occurrences, found {found} in {path}")
    return previous, previous.replace(find, str(args["replace"])), found


def _patch_preview(context: ToolContext, args: JsonObject) -> str:
    path = _path(context, args, for_write=True, allow_root=False)
    previous, updated, _ = _patch_content(path, args)
    return _diff(path, previous, updated)


def patch_file(context: ToolContext, args: JsonObject) -> ToolResult:
    path = _path(context, args, for_write=True, allow_root=False)
    _, updated, count = _patch_content(path, args)
    _atomic_text(path, updated, str(args["encoding"]))
    return ToolResult.success({"path": str(path), "replacements": count})


def make_dir(context: ToolContext, args: JsonObject) -> ToolResult:
    path = _path(context, args, for_write=True)
    path.mkdir(parents=bool(args["parents"]), exist_ok=bool(args["exist_ok"]))
    return ToolResult.success({"path": str(path)})


def delete_path(context: ToolContext, args: JsonObject) -> ToolResult:
    path = _path(context, args, for_write=True, allow_root=False, entry=True)
    if not path.exists() and not path.is_symlink() and args["missing_ok"]:
        return ToolResult.success({"path": str(path), "deleted": False})
    if path.is_symlink():
        path.unlink()
    elif path.is_dir():
        if args["recursive"]:
            shutil.rmtree(path)
        else:
            path.rmdir()
    else:
        path.unlink(missing_ok=bool(args["missing_ok"]))
    return ToolResult.success({"path": str(path), "deleted": True})


_WRITE_SCHEMA = object_schema(
    {"path": _PATH, "content": _CONTENT, "encoding": _ENCODING, "parents": _PARENTS},
    required=("path", "content"),
)
_WRITE_PATH = (PathRule("path", for_write=True, allow_root=False),)

TOOLS = (
    ToolSpec(
        "list_directory", "List the immediate entries in a workspace directory.",
        object_schema({"path": _DEFAULT_PATH}), Risk.LOW, list_directory,
        paths=(PathRule("path"),),
    ),
    ToolSpec(
        "read_file", "Read a text file using the selected encoding.",
        object_schema({"path": _PATH, "encoding": _ENCODING}, required=("path",)),
        Risk.LOW, read_file, paths=(PathRule("path"),),
    ),
    ToolSpec(
        "write_file", "Create or atomically replace a text file.",
        _WRITE_SCHEMA, Risk.MEDIUM, write_file, paths=_WRITE_PATH, preview=_write_preview,
    ),
    ToolSpec(
        "append_file", "Append text to a file, creating it when missing.",
        _WRITE_SCHEMA, Risk.MEDIUM, append_file, paths=_WRITE_PATH, preview=_append_preview,
    ),
    ToolSpec(
        "patch_file", "Replace text only when the exact expected occurrence count matches.",
        object_schema(
            {
                "path": _PATH, "find": {"type": "string", "minLength": 1},
                "replace": _CONTENT, "count": {"type": "integer", "minimum": 1, "default": 1},
                "encoding": _ENCODING,
            },
            required=("path", "find", "replace"),
        ),
        Risk.MEDIUM, patch_file, paths=_WRITE_PATH, preview=_patch_preview,
    ),
    ToolSpec(
        "make_dir", "Create a workspace directory.",
        object_schema(
            {
                "path": _PATH, "parents": _PARENTS,
                "exist_ok": {"type": "boolean", "default": True},
            },
            required=("path",),
        ),
        Risk.MEDIUM, make_dir, paths=(PathRule("path", for_write=True),),
    ),
    ToolSpec(
        "delete_path", "Delete a file, link, empty directory or explicitly requested tree.",
        object_schema(
            {
                "path": _PATH,
                "recursive": {"type": "boolean", "default": False},
                "missing_ok": {"type": "boolean", "default": False},
            },
            required=("path",),
        ),
        Risk.HIGH, delete_path,
        paths=(PathRule("path", for_write=True, allow_root=False, entry=True),),
    ),
)
