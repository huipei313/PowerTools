"""C 共享库对象：现场用 gcc 编译到系统临时目录，关闭时卸载并删除。"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..errors import ConfigError
from .base import Plant

ABI_VERSION = 1


class CSharedPlant(Plant):
    """ABI 见 examples/c_plugin/vp_plant.h。options: source（相对预设文件）、cflags。"""

    def __init__(self, options: dict, base_dir: Path):
        unknown = options.keys() - {"source", "cflags"}
        if "source" not in options or unknown:
            raise ConfigError("c_shared 的 options 只接受 source（必填）与 cflags")
        self._dir = Path(tempfile.mkdtemp(prefix="virtualplant_c_"))
        self._lib = None
        try:
            self._load(self._compile((base_dir / options["source"]).resolve(), options.get("cflags") or []))
        except BaseException:
            self.close()
            raise
        super().__init__(options, base_dir)

    def _compile(self, source: Path, cflags: list[str]) -> Path:
        if not source.is_file():
            raise ConfigError(f"C 源文件不存在：{source}")
        gcc = shutil.which("gcc")
        if gcc is None:
            raise ConfigError("未找到 gcc，无法编译 C 对象")
        out = self._dir / (source.stem + (".dll" if os.name == "nt" else ".so"))
        cmd = [gcc, "-O2", "-Wall", "-shared", "-static-libgcc", *map(str, cflags), "-o", str(out), str(source)]
        if os.name != "nt":
            cmd.insert(1, "-fPIC")
        done = subprocess.run([*cmd, "-lm"], capture_output=True, text=True, errors="replace")
        if done.returncode:
            raise ConfigError(f"C 对象编译失败：\n{done.stderr.strip()}")
        return out

    def _load(self, path: Path) -> None:
        self._lib = lib = ctypes.CDLL(str(path))
        try:
            lib.vp_abi_version.restype = ctypes.c_int
            if lib.vp_abi_version() != ABI_VERSION:
                raise ConfigError(f"C 对象 ABI 版本不匹配，需要 {ABI_VERSION}")
            names = {}
            for kind in ("params", "inputs", "outputs", "faults"):
                fn = getattr(lib, f"vp_{kind}")
                fn.restype = ctypes.c_char_p
                names[kind] = tuple(fn().decode().split())
            lib.vp_state_size.restype = ctypes.c_int
            size = lib.vp_state_size()
            array = ctypes.POINTER(ctypes.c_double)
            lib.vp_step.argtypes = [ctypes.c_double, *[array] * 5]
            lib.vp_step.restype = None
        except AttributeError as exc:
            raise ConfigError(f"C 对象缺少导出函数：{exc}") from exc
        self.PARAMS, self.INPUTS = names["params"], names["inputs"]
        self.OUTPUTS, self.FAULTS = names["outputs"], names["faults"]

        def buffer(n: int):
            return (ctypes.c_double * max(1, n))()

        self._x = buffer(size)
        self._u = buffer(len(self.INPUTS) + 1)
        self._p, self._f = buffer(len(self.PARAMS)), buffer(len(self.FAULTS))
        self._y = buffer(len(self.OUTPUTS))

    def reset(self) -> None:
        for i in range(len(self._x)):
            self._x[i] = 0.0

    def step(self, dt, inputs, params, faults):
        self._u[0] = inputs["enable"]
        for i, name in enumerate(self.INPUTS, 1):
            self._u[i] = inputs[name]
        for i, name in enumerate(self.PARAMS):
            self._p[i] = params[name]
        for i, name in enumerate(self.FAULTS):
            self._f[i] = faults.get(name, 0.0)
        self._lib.vp_step(dt, self._u, self._p, self._f, self._x, self._y)
        return dict(zip(self.OUTPUTS, self._y))

    def close(self) -> None:
        if self._lib is not None:
            handle, self._lib = self._lib._handle, None
            import _ctypes
            (_ctypes.FreeLibrary if os.name == "nt" else _ctypes.dlclose)(handle)
        shutil.rmtree(self._dir, ignore_errors=True)
