"""插件解析：内置短名、`包.模块:属性`、`相对路径.py:属性` 三种写法。"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Any

from .errors import ConfigError

BUILTIN: dict[str, dict[str, str]] = {
    "plant": {
        "buck_sync": "virtualplant.plants.buck:SyncBuck",
        "rlc_series": "virtualplant.plants.rlc:SeriesRLC",
        "dc_motor": "virtualplant.plants.dc_motor:DCMotor",
        "four_switch_buckboost": "virtualplant.plants.four_switch:FourSwitchBuckBoost",
        "c_shared": "virtualplant.plants.cshared:CSharedPlant",
    },
    "controller": {
        "pid": "virtualplant.engine.control:PID",
    },
    "fault": {
        "param_drift": "virtualplant.engine.faults:ParamDrift",
        "overload": "virtualplant.engine.faults:Overload",
        "sensor_bias": "virtualplant.engine.faults:SensorBias",
        "sensor_open": "virtualplant.engine.faults:SensorOpen",
        "sensor_stuck": "virtualplant.engine.faults:SensorStuck",
        "sensor_noise": "virtualplant.engine.faults:SensorNoise",
        "comm_loss": "virtualplant.engine.faults:CommLoss",
        "trip": "virtualplant.engine.faults:ForcedTrip",
        "plant_flag": "virtualplant.engine.faults:PlantFlag",
    },
    "protocol": {
        "web": "virtualplant.protocols.web:WebConsole",
        "vofa": "virtualplant.protocols.vofa:VofaStream",
        "scpi": "virtualplant.protocols.scpi:ScpiServer",
        "recorder": "virtualplant.protocols.recorder:Recorder",
    },
    "metric": {
        "basic": "virtualplant.records:basic_metrics",
    },
    "frame": {
        "justfloat": "virtualplant.protocols.vofa:encode_justfloat",
        "firewater": "virtualplant.protocols.vofa:encode_firewater",
    },
    "uplink": {
        "key_value": "virtualplant.protocols.uplink:KeyValueUplink",
    },
}


def resolve(kind: str, ref: str, base_dir: Path) -> Any:
    target = BUILTIN[kind].get(ref, ref)
    module_ref, sep, attr = target.rpartition(":")
    if not sep:
        known = "、".join(sorted(BUILTIN[kind]))
        raise ConfigError(f"未知的 {kind} 类型 {ref!r}；内置：{known}；插件写法：包.模块:类 或 文件.py:类")
    module = _load_file(base_dir / module_ref) if module_ref.endswith(".py") else _import(module_ref)
    try:
        return getattr(module, attr)
    except AttributeError:
        raise ConfigError(f"插件 {module_ref} 中没有 {attr}") from None


def _import(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise ConfigError(f"无法导入插件模块 {name}：{exc}") from exc


def _load_file(path: Path) -> Any:
    path = path.resolve()
    if not path.is_file():
        raise ConfigError(f"插件文件不存在：{path}")
    name = f"_vp_plugin_{path.stem}_{hashlib.sha1(str(path).encode()).hexdigest()[:10]}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        del sys.modules[name]
        raise ConfigError(f"插件 {path.name} 加载失败：{exc}") from exc
    return module
