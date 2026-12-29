"""JSON-RPC 2.0 分发器：与传输无关，协议插件可注册自己的方法。"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Callable
from typing import Any

from .. import __version__
from ..errors import ConfigError, OutputLockedError, ParamValueError, UnknownNameError
from ..export import export_params
from ..hub import Hub

log = logging.getLogger(__name__)

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
OUTPUT_LOCKED = -32001


class RpcDispatcher:
    def __init__(self) -> None:
        self.methods: dict[str, tuple[Callable, bool, inspect.Signature]] = {}
        self.register("rpc.methods", lambda: sorted(self.methods))

    def register(self, name: str, fn: Callable, session: bool = False) -> None:
        """session=True 时首个参数为连接会话对象。"""
        if name in self.methods:
            raise ConfigError(f"JSON-RPC 方法重复注册：{name}")
        self.methods[name] = (fn, session, inspect.signature(fn))

    def handle(self, text: str | bytes, session: Any = None) -> str | None:
        try:
            request = json.loads(text)
        except (ValueError, RecursionError):
            return _dump(_error(None, PARSE_ERROR, "不是合法 JSON"))
        if isinstance(request, list):
            if not request:
                return _dump(_error(None, INVALID_REQUEST, "空批处理"))
            replies = [r for item in request if (r := self._one(item, session)) is not None]
            return _dump(replies) if replies else None
        reply = self._one(request, session)
        return None if reply is None else _dump(reply)

    def _one(self, request: Any, session: Any) -> dict | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" \
                or not isinstance(request.get("method"), str):
            return _error(None, INVALID_REQUEST, "需要 jsonrpc=2.0 与 method")
        silent = "id" not in request
        reply = self._call(request, session)
        return None if silent else reply

    def _call(self, request: dict, session: Any) -> dict:
        rid, params = request.get("id"), request.get("params", {})
        if request["method"] not in self.methods:
            return _error(rid, METHOD_NOT_FOUND, f"未知方法：{request['method']}")
        fn, wants_session, signature = self.methods[request["method"]]
        if not isinstance(params, (dict, list)):
            return _error(rid, INVALID_PARAMS, "params 应为对象或数组")
        args = [session] if wants_session else []
        args, kwargs = (args + params, {}) if isinstance(params, list) else (args, params)
        try:
            signature.bind(*args, **kwargs)
        except TypeError as exc:
            return _error(rid, INVALID_PARAMS, str(exc))
        try:
            return {"jsonrpc": "2.0", "id": rid, "result": fn(*args, **kwargs)}
        except OutputLockedError as exc:
            return _error(rid, OUTPUT_LOCKED, str(exc))
        except (ParamValueError, UnknownNameError, ConfigError) as exc:
            return _error(rid, INVALID_PARAMS, str(exc))
        except Exception as exc:
            log.exception("JSON-RPC 方法 %s 异常", request["method"])
            return _error(rid, INTERNAL, f"{type(exc).__name__}: {exc}")


def _error(rid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def register_core(rpc: RpcDispatcher, hub: Hub, adapters: Callable[[], list]) -> None:
    def param_set(name: str | None = None, value: Any = None, values: dict | None = None) -> dict:
        if (name is None) == (values is None) or (values is not None and not isinstance(values, dict)):
            raise ParamValueError("请提供 name + value，或 values 对象")
        return hub.set_params(values if values is not None else {name: value}, "JSON-RPC")

    def param_get(name: str | None = None) -> Any:
        if name is None:
            return dict(hub.sim.values)
        if name not in hub.sim.values:
            raise UnknownNameError(f"未知参数：{name}")
        return hub.sim.values[name]

    def flag(value: Any) -> bool:
        if not isinstance(value, bool):
            raise ParamValueError("需要 true / false")
        return value

    def then_state(fn: Callable) -> Callable:
        def call(*args, **kwargs):
            fn(*args, **kwargs)
            return hub.state()
        call.__signature__ = inspect.signature(fn)
        return call

    def load(name: str) -> dict:
        hub.load_preset(name)
        return hub.describe()

    rpc.register("system.info", lambda: {
        "name": "VirtualPlant", "version": __version__, "simulated": True, "notice": "虚拟仿真数据，非硬件实测",
        "protocols": [{"name": a.name, "endpoint": a.endpoint()} for a in adapters()]})
    rpc.register("system.describe", hub.describe)
    rpc.register("state.get", hub.state)
    rpc.register("event.history", lambda: list(hub.history))
    rpc.register("preset.list", hub.presets)
    rpc.register("preset.load", load)
    rpc.register("param.get", param_get)
    rpc.register("param.set", param_set)
    rpc.register("param.reset", then_state(hub.reset_params))
    rpc.register("param.export", lambda: {"name": f"virtualplant_sim_{hub.sim.preset.name}_params.txt",
                                          "text": export_params(hub.sim)})
    rpc.register("output.set", then_state(lambda on: hub.set_output(flag(on), "JSON-RPC")))
    rpc.register("protection.clear", then_state(hub.clear_trip))
    rpc.register("fault.list", lambda: [f.describe() | {"active": f.active_since is not None}
                                        for f in hub.sim.faults.faults.values()])
    rpc.register("fault.inject", then_state(lambda id: hub.inject_fault(id)))
    rpc.register("fault.clear", then_state(lambda id=None: hub.clear_fault(id)))
    rpc.register("sim.pause", then_state(lambda paused=True: hub.set_paused(flag(paused))))
    rpc.register("sim.reset", then_state(hub.reset))
    rpc.register("sim.speed", then_state(lambda time_scale: hub.set_time_scale(time_scale)))
