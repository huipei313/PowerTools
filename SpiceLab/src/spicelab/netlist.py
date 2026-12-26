"""LTspice 网表读取、分析类型识别与内存内改写（从不写回源文件）。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .units import format_number, parse_number

_ANALYSES = {"tran", "ac", "op", "dc", "noise", "tf", "four"}
_INCLUDE = re.compile(
    r"^(\s*\.(?:include|inc|lib)\s+)(\"[^\"]+\"|'[^']+'|[^;\r\n]+?)(\s*(?:;.*)?)$", re.IGNORECASE
)
_WAVEFILE = re.compile(r"(wavefile\s*=\s*)(\"[^\"]+\"|[^\s;\"]+)", re.IGNORECASE)
_ASSIGN = re.compile(r"([A-Za-z_]\w*)\s*=(?!=)")
_DB_EXTREME = re.compile(r"\bac\s+\w+\s+(?:max|min|pp|avg|rms)\s+db\(", re.IGNORECASE)
_MEAS_ANALYSES ={"ac", "dc", "op", "tran", "tf", "noise"}


class NetlistError(ValueError):
    pass


@dataclass(frozen=True)
class Measure:
    name: str
    returns_position: bool  # `.meas x WHEN ...` 的结果是触发点位置，而不是等号右侧的比较值


@dataclass(frozen=True)
class _Logical:
    start: int
    end: int
    text: str
    depth: int

    @property
    def keyword(self) -> str:
        head = self.text.split(None, 1)[0].lower() if self.text.strip() else ""
        return head[1:] if head.startswith(".") else ""


def decode_text(raw: bytes) -> str:
    """兼容 UTF-8/UTF-16（含无 BOM）/cp1252，LTspice 的不同版本与报错路径会混用这些编码。"""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    head = raw[:400]
    if head and head[1::2].count(0) > len(head) // 4:
        return raw.decode("utf-16-le", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def encode_netlist(text: str) -> bytes:
    """LTspice 24 按 cp1252 读取 .cir，UTF-8 的 µ 会变成乱码并导致报错，因此统一换成 u。"""
    return text.replace("µ", "u").replace("μ", "u").encode("cp1252", errors="replace")


def _strip_comment(line: str) -> str:
    return line.split(";", 1)[0].rstrip()


def _assignments(body: str) -> list[tuple[str, int, int]]:
    """返回 `.param` 主体内每个顶层赋值的 (名称, 值起点, 值终点)。"""
    found: list[tuple[str, int, int]] = []
    depth, quote, i = 0, "", 0
    while i < len(body):
        char = body[i]
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
        elif depth == 0 and (i == 0 or not (body[i - 1].isalnum() or body[i - 1] == "_")):
            if match := _ASSIGN.match(body, i):
                if found:
                    name, start, _ = found[-1]
                    found[-1] = (name, start, i)
                found.append((match.group(1), match.end(), len(body)))
                i = match.end()
                continue
        i += 1
    return found


class Netlist:
    def __init__(self, text: str, path: Path | None = None):
        self.path = path
        self.lines = text.splitlines()
        self._logical = list(self._scan())
        self.parameters: dict[str, tuple[str, str]] = {}
        for item in self._top("param"):
            body = self._param_body(item)
            for name, start, end in _assignments(body):
                self.parameters[name.lower()] = (name, body[start:end].strip().rstrip(","))
        self.measures: dict[str, Measure] = {}
        for item in self._logical:
            if item.keyword in ("meas", "measure"):
                tokens = item.text.split()[1:]
                if tokens and tokens[0].lower() in _MEAS_ANALYSES:
                    tokens = tokens[1:]
                if tokens:
                    is_when = len(tokens) > 1 and tokens[1].lower().startswith("when")
                    self.measures[tokens[0].lower()] = Measure(tokens[0], is_when)
        self.analyses = {i.keyword for i in self._logical if i.keyword in _ANALYSES}
        self.elements = {
            i.text.split()[0].lower() for i in self._logical if i.depth == 0 and not i.keyword
        }
        self.warnings: list[str] = []
        if self._top("step"):
            self.warnings.append("网表自带 .step，已在临时副本中移除（扫描由 SpiceLab 统一调度）")
        for item in self._logical:
            if item.keyword in ("meas", "measure") and _DB_EXTREME.search(item.text):
                self.warnings.append(
                    f"`{item.text}`：AC 分析中 LTspice 对 db() 的复数模求极值，结果不是最大/最小增益；"
                    "请改用 mag(...) 并设置 component: db"
                )

    @classmethod
    def load(cls, path: Path) -> Netlist:
        if not path.is_file():
            raise NetlistError(f"找不到网表: {path}")
        netlist = cls(decode_text(path.read_bytes()), path)
        if not netlist.analyses:
            raise NetlistError(f"{path.name} 中没有分析指令（.tran / .ac / ...）")
        return netlist

    @property
    def parallel_safe(self) -> bool:
        """只有纯 .ac 网表允许并发，其余一律按瞬态处理（串行）。"""
        return self.analyses == {"ac"}

    def nominal(self, name: str) -> float | None:
        entry = self.parameters.get(name.lower())
        if entry is None:
            return None
        try:
            return parse_number(entry[1].strip("{}'\" "))
        except ValueError:
            return None

    def _scan(self) -> Iterable[_Logical]:
        depth = 0
        i = 1  # SPICE 首行恒为标题
        while i < len(self.lines):
            line = self.lines[i]
            if not line.strip() or line.lstrip().startswith(("*", ";")):
                i += 1
                continue
            start, parts = i, [_strip_comment(line).strip()]
            while i + 1 < len(self.lines) and self.lines[i + 1].lstrip().startswith("+"):
                i += 1
                parts.append(_strip_comment(self.lines[i]).strip()[1:])
            i += 1
            item = _Logical(start, i, " ".join(parts), depth)
            if item.keyword == "end":
                return
            if item.keyword == "subckt":
                depth += 1
            elif item.keyword == "ends":
                depth = max(0, depth - 1)
            yield item

    def _top(self, *keywords: str) -> list[_Logical]:
        return [i for i in self._logical if i.depth == 0 and i.keyword in keywords]

    @staticmethod
    def _param_body(item: _Logical) -> str:
        parts = item.text.split(None, 1)
        return parts[1] if len(parts) > 1 else ""

    def render(
        self,
        params: Mapping[str, float | str] | None = None,
        temperature: float | None = None,
        remove: Iterable[str] = (),
    ) -> str:
        wanted = {k.lower(): v for k, v in (params or {}).items()}
        removed = {name.lower() for name in remove}
        if unknown := wanted.keys() - self.parameters.keys():
            raise NetlistError(f"网表中没有这些 .param: {', '.join(sorted(unknown))}")
        if unknown := removed - self.elements:
            raise NetlistError(f"网表顶层没有这些元件: {', '.join(sorted(unknown))}")

        lines: list[str | None] = list(self.lines)

        def replace(item: _Logical, text: str) -> None:
            lines[item.start : item.end] = [text, *[None] * (item.end - item.start - 1)]

        for item in self._logical:
            if item.depth:
                continue
            key = item.keyword
            if key == "param":
                body = self._param_body(item)
                assigned = _assignments(body)
                if any(name.lower() in wanted for name, _, _ in assigned):
                    rendered = [
                        f"{name}={self._value(wanted[name.lower()])}"
                        if name.lower() in wanted
                        else f"{name}={body[start:end].strip().rstrip(',')}"
                        for name, start, end in assigned
                    ]
                    replace(item, ".param " + " ".join(rendered))
            elif key == "step":
                replace(item, "* [SpiceLab] removed: " + item.text)
            elif temperature is not None and key == "temp":
                replace(item, "* [SpiceLab] replaced: " + item.text)
            elif temperature is not None and key in ("option", "options"):
                replace(item, re.sub(r"\btemp\s*=\s*\S+", "", item.text, flags=re.IGNORECASE))
            elif not key and item.text.split()[0].lower() in removed:
                replace(item, "* [SpiceLab] removed: " + item.text)

        output = [line for line in lines if line is not None]
        if temperature is not None:
            output.insert(1, f".temp {format_number(temperature)}")
        return "\n".join(output) + "\n"

    @staticmethod
    def _value(value: float | str) -> str:
        if isinstance(value, str):
            if "\n" in value or "\r" in value:
                raise NetlistError("参数表达式不能包含换行")
            return "{" + value.strip().strip("{}") + "}"
        return format_number(value)


def materialize(text: str, source_dir: Path, work_dir: Path, filename: str) -> Path:
    """把网表及其相对路径依赖写入工作目录；依赖改为唯一的扁平文件名，递归处理嵌套引用。

    找不到的引用保持原样，由 LTspice 在自带库中搜索。
    """
    copied: dict[Path, str] = {}

    def localize(content: str, base: Path) -> str:
        def resolve(token: str) -> str | None:
            candidate = Path(token.strip().strip("\"'"))
            source = candidate if candidate.is_absolute() else base / candidate
            if not source.is_file():
                return None
            source = source.resolve()
            if source not in copied:
                copied[source] = f"dep{len(copied)}_{re.sub(r'[^A-Za-z0-9_.-]', '_', source.name)}"
                raw = source.read_bytes()
                inner = raw.decode("latin-1")
                rewritten = localize(inner, source.parent)
                (work_dir / copied[source]).write_bytes(
                    raw if rewritten == inner else rewritten.encode("latin-1")
                )
            return copied[source]

        def fix(line: str) -> str:
            if match := _INCLUDE.match(line):
                name = resolve(match.group(2))
                return f'{match.group(1)}"{name}"{match.group(3)}' if name else line
            return _WAVEFILE.sub(
                lambda m: f'{m.group(1)}"{name}"' if (name := resolve(m.group(2))) else m.group(0),
                line,
            )

        return "\n".join(fix(line) for line in content.split("\n"))

    target = work_dir / filename
    target.write_bytes(encode_netlist(localize(text, source_dir)))
    return target
