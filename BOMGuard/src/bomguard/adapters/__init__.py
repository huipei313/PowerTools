"""输入适配器：按文件内容识别格式，统一输出 ``Board``。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

from ..model import BomGuardError, Board
from .epro2 import load_epro2
from .tabular import load_tabular


def load_board(path: str | Path, options: dict[str, Any]) -> Board:
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise BomGuardError(f"无法读取 {path}：{exc.strerror or exc}") from exc
    if not data:
        raise BomGuardError(f"{path.name} 是空文件")
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
        except zipfile.BadZipFile as exc:
            raise BomGuardError(f"{path.name} 不是完整的压缩包：{exc}") from exc
        if "[Content_Types].xml" not in names:
            return load_epro2(path, data, options)
    if options["board"]:
        raise BomGuardError(f"{path.name} 不是 .epro2 工程，不能使用 --board / input.board")
    return load_tabular(path, data, options)
