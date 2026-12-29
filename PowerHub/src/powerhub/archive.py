"""Confine archive entries and keep incomplete generations out of report listings."""

from __future__ import annotations

import os
import re
import stat
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", re.I)
LOCK_WAIT = 5.0


def valid_segment(name: str) -> bool:
    return bool(name and not name.endswith((".", " ")) and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
                and not _DEVICE.fullmatch(name.split(".")[0].strip()))


def listed_segment(name: str) -> bool:
    """Names shown in listings and accepted in /view/ URLs; dot folders are internal."""
    return valid_segment(name) and not name.startswith(".")


def local_path(root: Path, *parts: str) -> Path | None:
    path = root.resolve()
    for name in parts:
        if not valid_segment(name):
            return None
        path = path / name
        try:
            if path.is_symlink() or path.resolve() != path:
                return None
        except (OSError, RuntimeError):
            return None
    return path


def _leads_elsewhere(info: os.stat_result) -> bool:
    """Windows sets this "name surrogate" bit on symlinks and junctions."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def directories(root: Path) -> list[Path]:
    """Folders directly inside root, without links. One scan, because archives grow to thousands of reports."""
    if not root.is_dir():
        return []
    root = root.resolve()
    with os.scandir(root) as entries:
        names = [entry.name for entry in entries if listed_segment(entry.name) and entry.is_dir(follow_symlinks=False)
                 and not _leads_elsewhere(entry.stat(follow_symlinks=False))]
    return sorted(root / name for name in names)


def local_file(folder: Path, name: str) -> bool:
    """Whether a folder from directories() or current_report() holds this file itself rather than a link."""
    try:
        info = os.lstat(folder / name)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and not _leads_elsewhere(info)


def tree_size(folder: Path) -> int:
    """Bytes stored below folder, without following links."""
    size, pending = 0, [folder]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if _leads_elsewhere(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(entry.path)
                    else:
                        size += info.st_size
        except OSError:
            continue
    return size


def old_versions(report: Path) -> tuple[int, int]:
    """How many replaced versions of a report are still stored, and their bytes."""
    try:
        active = current_report(report)
    except (OSError, ValueError):
        return 0, 0
    if active == report:
        return 0, 0
    # The first version stays at the top level, so the folder holds one more than .powerhub-versions.
    return len(directories(active.parent)), tree_size(report) - tree_size(active)


def _retry_locked(action) -> None:
    """Windows refuses to move files that an indexer or virus scanner is still reading."""
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            action()
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.02)


# On Windows, opening the pointer during replace() can fail with PermissionError.
_POINTER_LOCK = threading.Lock()


def current_report(folder: Path) -> Path:
    with _POINTER_LOCK:
        pointer = local_path(folder, ".powerhub-current")
        if not pointer or not pointer.is_file():
            return folder
        version = pointer.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", version):
        raise ValueError("报告版本号无效")
    active = local_path(folder, ".powerhub-versions", version)
    if not active or not active.is_dir():
        raise ValueError("报告版本不可用")
    return active


@contextmanager
def staged_report(root: Path, *parts: str):
    root.mkdir(parents=True, exist_ok=True)
    if local_path(root, *parts) is None:
        raise ValueError("报告目录无效")
    with tempfile.TemporaryDirectory(prefix=".phb-", dir=root, ignore_cleanup_errors=True) as tmp:
        stage = Path(tmp) / "report"
        stage.mkdir()
        yield stage
        target = local_path(root, *parts)
        if target is None:
            raise ValueError("报告目录已更改")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            _retry_locked(lambda: stage.rename(target))
            return
        versions = local_path(target, ".powerhub-versions")
        pointer = local_path(target, ".powerhub-current")
        if not versions or not pointer:
            raise ValueError("报告版本目录无效")
        versions.mkdir(exist_ok=True)
        version = uuid.uuid4().hex
        _retry_locked(lambda: stage.rename(versions / version))
        next_pointer = Path(tmp) / "current"
        next_pointer.write_text(version, encoding="ascii")

        def publish() -> None:
            with _POINTER_LOCK:
                next_pointer.replace(pointer)

        _retry_locked(publish)
