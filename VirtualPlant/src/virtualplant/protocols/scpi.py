"""SCPI：命令树完全由 scpi_map.yaml 定义，附带通信心跳超时安全关断。"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import __version__
from ..engine.preset import check_keys, load_yaml, number
from ..errors import (ConfigError, OutputLockedError, ParamRangeError, ParamValueError, UnknownNameError)
from ..hub import Hub
from .base import ProtocolAdapter


class ScpiError(Exception):
    MESSAGES = {
        -104: "Data type error", -108: "Parameter not allowed", -109: "Missing parameter",
        -113: "Undefined header", -200: "Execution error", -221: "Settings conflict", -222: "Data out of range",
        -224: "Illegal parameter value", -241: "Hardware missing", -350: "Queue overflow",
        -363: "Input buffer overrun", -365: "Time out error",
    }

    def __init__(self, code: int, detail: str = ""):
        self.code = code
        self.text = self.MESSAGES[code] + (f"; {detail}" if detail else "")
        super().__init__(self.text)

    def __str__(self) -> str:
        return f'{self.code},"{self.text.replace(chr(34), chr(39))}"'


# ---- 命令头 ----

_NODE = re.compile(r"(\[)?:?(\*?[A-Za-z_]+\d*)(\])?")


def compile_header(header: str) -> re.Pattern[str]:
    """`[SOURce]:VOLTage[:LEVel]` -> 匹配长短写与可省略节点的正则（输入先转大写）。"""
    pattern, pos = "", 0
    while pos < len(header):
        m = _NODE.match(header, pos)
        if not m or bool(m[1]) != bool(m[3]):
            raise ConfigError(f"SCPI 命令头写法有误：{header!r}")
        name = m[2]
        short = re.match(r"\*?[A-Z_]*", name)[0] + re.search(r"\d*$", name)[0]
        if not short.strip("*"):
            raise ConfigError(f"SCPI 节点 {name!r} 需要用大写标出短写形式")
        node = f"(?::(?:{re.escape(name.upper())}|{re.escape(short)}))"
        pattern += node + ("?" if m[1] else "")
        pos = m.end()
    return re.compile(pattern)


# ---- 参数 ----

_NUMBER = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?)\s*([A-Z%/]*)", re.I)
_UNITS = ("OHM", "RPM", "HZ", "PCT", "NM", "V", "A", "W", "S", "F", "H", "%")
_PREFIX = {"": 1.0, "P": 1e-12, "N": 1e-9, "U": 1e-6, "M": 1e-3, "K": 1e3, "MA": 1e6, "G": 1e9}


def parse_number(text: str) -> float:
    m = _NUMBER.fullmatch(text.strip())
    if not m:
        raise ScpiError(-104, text)
    suffix = m[2].upper()
    if suffix in ("MHZ", "MOHM"):
        return float(m[1]) * 1e6
    # 先认单位再认词头：100MA 是 100 毫安，不是 100 兆。
    for unit in (*_UNITS, ""):
        if suffix.endswith(unit) and suffix[:len(suffix) - len(unit)] in _PREFIX:
            return float(m[1]) * _PREFIX[suffix[:len(suffix) - len(unit)]]
    raise ScpiError(-104, text)


def parse_bool(text: str) -> bool:
    key = text.strip().upper()
    if key in ("ON", "1"):
        return True
    if key in ("OFF", "0"):
        return False
    raise ScpiError(-224, text)


def unquote(text: str) -> str:
    text = text.strip()
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'" else text


def split_outside_quotes(text: str, sep: str) -> list[str]:
    parts, quote, current = [], "", ""
    for ch in text:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == sep:
            parts.append(current)
            current = ""
            continue
        current += ch
    return [*parts, current]


# ---- 解释器 ----

@dataclass(slots=True)
class Command:
    header: str
    pattern: re.Pattern[str]
    query: Callable[[list[str]], str] | None
    write: Callable[[list[str]], None] | None


class ScpiInterpreter:
    """与传输方式无关的 SCPI 解释器；TCP 与网页终端共用同一实例、错误队列与看门狗。"""

    def __init__(self, hub: Hub, map_path: Path, clock: Callable[[], float] = time.monotonic,
                 link: str = "scpi"):
        self.hub, self.clock, self.link = hub, clock, link
        self.errors: deque[str] = deque()
        data = load_yaml(map_path)
        check_keys(data, map_path.name, {"commands"}, {"identity", "heartbeat"})
        self.identity = str(data.get("identity", "VirtualPlant,{preset},SIMULATED,{version}"))
        beat = check_keys(data.get("heartbeat") or {}, "heartbeat", set(), {"timeout", "enabled"})
        self.timeout = number(beat.get("timeout", 3), "heartbeat.timeout")
        if self.timeout <= 0:
            raise ConfigError("heartbeat.timeout 必须大于 0")
        self.beat_enabled = bool(beat.get("enabled", True))
        self.armed = False
        self.owner: Any = None
        self._session: Any = None
        self.last_seen = clock()
        self.actions: dict[str, tuple[Callable | None, Callable | None]] = {
            "identify": (self._identify, None),
            "clear_status": (None, self._no_args(self.errors.clear)),
            "reset": (None, self._no_args(self._reset)),
            "complete": (lambda a: "1", self._no_args(lambda: None)),
            "error": (self._next_error, None),
            "output": (lambda a: str(int(self.hub.sim.output)), self._output),
            "protection": (lambda a: self.hub.sim.trip["id"] if self.hub.sim.trip else "0",
                           self._no_args(self.hub.clear_trip)),
            "param": (self._param_query, self._param_write),
            "fault_inject": (None, lambda a: self.hub.inject_fault(self._one(a))),
            "fault_clear": (None, lambda a: self.hub.clear_fault(self._one(a) if a else None)),
            "fault_active": (lambda a: ",".join(self.hub.sim.faults.active()) or "0", None),
            "preset": (lambda a: self.hub.sim.preset.name, lambda a: self.hub.load_preset(self._one(a))),
            "time_scale": (lambda a: f"{self.hub.time_scale:g}",
                           lambda a: self.hub.set_time_scale(parse_number(self._one(a)))),
            "heartbeat": (lambda a: str(int(self.controls(self._session))), self._no_args(self._beat)),
            "heartbeat_timeout": (lambda a: f"{self.timeout:g}", self._set_timeout),
            "heartbeat_enable": (lambda a: str(int(self.beat_enabled)), self._set_beat_enabled),
        }
        if not isinstance(data["commands"], list):
            raise ConfigError("commands 应为列表")
        self.commands = [self._command(raw, i) for i, raw in enumerate(data["commands"])]

    # ---- 映射装配 ----

    def _command(self, raw: Any, i: int) -> Command:
        where = f"commands[{i}]"
        check_keys(raw, where, {"header"}, {"param", "signal", "action", "text", "scale", "format", "access", "average"})
        kinds = [k for k in ("param", "signal", "action", "text") if k in raw]
        if len(kinds) != 1:
            raise ConfigError(f"{where} 需要且只能有 param / signal / action / text 之一")
        header, kind = str(raw["header"]), kinds[0]
        target = str(raw[kind])
        scale = number(raw.get("scale", 1), f"{where}.scale")
        if scale == 0:
            raise ConfigError(f"{where}.scale 不能为 0")
        fmt = str(raw.get("format", ".6g"))
        try:
            format(1.0, fmt)
        except ValueError:
            raise ConfigError(f"{where}.format 不是合法的数字格式：{fmt!r}") from None
        if kind == "param":
            query = lambda a: format(self._bound(target, a) / scale, fmt)
            write = lambda a: self._set_param(target, self._one(a), scale)
        elif kind == "signal":
            query, write = (lambda a: format(self._signal(target, a) / scale, fmt)), None
        elif kind == "text":
            query, write = (lambda a: target), None
        else:
            if target not in self.actions:
                raise ConfigError(f"{where}.action 未知：{target}；可用：{'、'.join(self.actions)}")
            query, write = self.actions[target]
        if "average" in raw:
            seconds = number(raw["average"], f"{where}.average")
            if kind != "signal" or seconds <= 0:
                raise ConfigError(f"{where}.average 只用于 signal，且必须大于 0")
            query = lambda a: format(self._average(target, a) / scale, fmt)
            self.hub.watch_average(target, seconds)
        access = raw.get("access", "rw")
        if access not in ("r", "w", "rw"):
            raise ConfigError(f"{where}.access 只能是 r / w / rw")
        return Command(header, compile_header(header), query if "r" in access else None,
                       write if "w" in access else None)

    # ---- 执行 ----

    def controls(self, session: Any) -> bool:
        """该会话是否为当前输出的主控（最后一个执行 OUTP ON 的会话）。"""
        return self.armed and self.owner is session

    def execute(self, line: str, session: Any = None) -> str | None:
        """执行一行（可含分号复合命令），返回查询结果；出错写入错误队列。"""
        if not self.hub.link_ok(self.link):
            return None
        self._session = session
        # 只有主控会话的命令才算心跳，否则旁路监视客户端会掩盖主控掉线。
        if self.controls(session):
            self.last_seen = self.clock()
        replies, path = [], ""
        for unit in split_outside_quotes(line.strip(), ";"):
            unit = unit.strip()
            if not unit:
                continue
            try:
                reply, path = self._unit(unit, path)
                if reply is not None:
                    replies.append(reply)
            except ScpiError as exc:
                self._push(str(exc))
                break
        return ";".join(replies) if replies else None

    def _unit(self, unit: str, path: str) -> tuple[str | None, str]:
        head, tail = (*unit.split(None, 1), "")[:2]
        args = [a.strip() for a in split_outside_quotes(tail, ",")] if tail.strip() else []
        is_query = head.endswith("?")
        name = head.rstrip("?").upper()
        # SCPI 复合命令：无前导冒号时先按上一条命令的路径查找，再从根查找。
        candidates = [name] if name.startswith(":") else [f"{path}:{name}", f":{name}"]
        for full in candidates:
            for cmd in self.commands:
                if cmd.pattern.fullmatch(full):
                    handler = cmd.query if is_query else cmd.write
                    if handler is None:
                        raise ScpiError(-113, head)
                    reply = self._call(handler, args)
                    new_path = path if name.startswith("*") else full.rpartition(":")[0]
                    return (reply if is_query else None), new_path
        raise ScpiError(-113, head)

    @staticmethod
    def _call(handler: Callable, args: list[str]) -> str | None:
        try:
            return handler(args)
        except ParamRangeError as exc:
            raise ScpiError(-222, str(exc)) from exc
        except ParamValueError as exc:
            raise ScpiError(-224, str(exc)) from exc
        except UnknownNameError as exc:
            raise ScpiError(-241, str(exc)) from exc
        except OutputLockedError as exc:
            raise ScpiError(-221, str(exc)) from exc
        except ScpiError:
            raise
        except Exception as exc:
            raise ScpiError(-200, str(exc)) from exc

    def _push(self, text: str) -> None:
        if len(self.errors) >= 20:
            self.errors[-1] = str(ScpiError(-350))
        else:
            self.errors.append(text)
        self.hub.emit("scpi", f"SCPI 错误 {text}")

    # ---- 看门狗 ----

    def poll_watchdog(self) -> bool:
        """SCPI 开启输出后，超过 timeout 未收到任何命令则安全关断。返回是否触发。"""
        if not self.hub.sim.output and not (self.hub.sim.trip and self.hub.sim.trip["retry_at"] is not None):
            self.armed = False
        if not (self.armed and self.beat_enabled) or self.clock() - self.last_seen <= self.timeout:
            return False
        self.armed = False
        self.hub.set_output(False, f"SCPI 心跳超时 {self.timeout:g} s")
        self._push(str(ScpiError(-365, "heartbeat lost, output off")))
        return True

    # ---- 动作 ----

    @staticmethod
    def _one(args: list[str]) -> str:
        if len(args) != 1:
            raise ScpiError(-109 if not args else -108)
        return unquote(args[0])

    @staticmethod
    def _no_args(fn: Callable[[], Any]) -> Callable[[list[str]], None]:
        def run(args: list[str]) -> None:
            if args:
                raise ScpiError(-108)
            fn()
        return run

    def _identify(self, args: list[str]) -> str:
        return self.identity.replace("{preset}", self.hub.sim.preset.name).replace("{version}", __version__)

    def _next_error(self, args: list[str]) -> str:
        return self.errors.popleft() if self.errors else '0,"No error"'

    def _reset(self) -> None:
        self.hub.reset()
        self.hub.reset_params()

    def _output(self, args: list[str]) -> None:
        on = parse_bool(self._one(args))
        self.hub.set_output(on, "SCPI")
        self.armed, self.owner, self.last_seen = on, self._session if on else None, self.clock()

    def _beat(self) -> None:
        if self.armed and not self.controls(self._session):
            raise ScpiError(-221, "output is controlled by another session")

    def _spec(self, ref: str):
        name = self.hub.resolve_role(ref)
        spec = self.hub.sim.preset.params.get(name)
        if spec is None:
            raise UnknownNameError(f"{name} 不是可设定参数")
        return spec

    def _bound(self, ref: str, args: list[str]) -> float:
        spec = self._spec(ref)
        if not args:
            return self.hub.sim.values[spec.name]
        return self._keyword(spec, self._one(args))

    @staticmethod
    def _keyword(spec, text: str) -> float:
        key = text.upper()
        for keys, value in ((("MIN", "MINIMUM"), spec.min), (("MAX", "MAXIMUM"), spec.max),
                            (("DEF", "DEFAULT"), spec.value)):
            if key in keys:
                return value
        raise ScpiError(-224, text)

    def _set_param(self, ref: str, text: str, scale: float = 1.0) -> None:
        spec = self._spec(ref)
        if spec.kind == "bool":
            value: float = float(parse_bool(text))
        elif re.match(r"(MIN|MAX|DEF)", text, re.I):
            value = self._keyword(spec, text)
        else:
            value = parse_number(text) * scale
        self.hub.set_params({spec.name: value}, "SCPI")

    def _signal(self, ref: str, args: list[str]) -> float:
        if args:
            raise ScpiError(-108)
        return self.hub.sim.sig[self.hub.resolve_role(ref)]

    def _average(self, ref: str, args: list[str]) -> float:
        if args:
            raise ScpiError(-108)
        return self.hub.average(ref)

    def _param_query(self, args: list[str]) -> str:
        return f"{self.hub.sim.values[self._spec(self._one(args)).name]:.6g}"

    def _param_write(self, args: list[str]) -> None:
        if len(args) != 2:
            raise ScpiError(-109 if len(args) < 2 else -108)
        self._set_param(unquote(args[0]), args[1])

    def _set_timeout(self, args: list[str]) -> None:
        value = parse_number(self._one(args))
        if not 0.1 <= value <= 3600:
            raise ScpiError(-222, "0.1~3600 s")
        self.timeout = value

    def _set_beat_enabled(self, args: list[str]) -> None:
        self.beat_enabled = parse_bool(self._one(args))


class ScpiServer(ProtocolAdapter):
    OPTIONS = {"host": None, "port": 5025, "map": "scpi_map.yaml"}
    MAX_LINE = 4096

    def __init__(self, name, ctx, options):
        super().__init__(name, ctx, options)
        self.scpi = ScpiInterpreter(ctx.hub, ctx.base_dir / self.opt["map"], link=name)
        self.writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._serve, self.host, self.opt["port"], limit=self.MAX_LINE)
        self.port = self.server.sockets[0].getsockname()[1]
        self.rpc.register("scpi.execute", self._rpc_execute, session=True)
        self.rpc.register("scpi.commands", lambda: [c.header for c in self.scpi.commands])
        self.watchdog = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        self.watchdog.cancel()
        self.server.close()
        for writer in list(self.writers):
            writer.close()

    def endpoint(self) -> str:
        return f"tcp://{self.host}:{self.port}（SCPI）"

    def _rpc_execute(self, session: Any, line: str) -> dict:
        before = len(self.scpi.errors)
        reply = self.scpi.execute(str(line), session)
        errors = list(self.scpi.errors)
        return {"reply": reply, "error": errors[-1] if len(errors) > before else None,
                "controls": self.scpi.controls(session)}

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(0.05)
            self.scpi.poll_watchdog()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.writers.add(writer)
        try:
            while True:
                try:
                    line = await reader.readuntil(b"\n")
                except asyncio.LimitOverrunError:
                    self.scpi._push(str(ScpiError(-363)))
                    break
                reply = self.scpi.execute(line.decode("utf-8", "replace"), writer)
                if reply is not None:
                    writer.write(reply.encode("utf-8") + b"\n")
                    await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.writers.discard(writer)
            writer.close()
