import os
import shutil
import subprocess
import sys

import pytest
from conftest import ROOT

from virtualplant.errors import ConfigError
from virtualplant.plants.cshared import CSharedPlant

pytestmark = pytest.mark.skipif(shutil.which("gcc") is None, reason="未安装 gcc")
EXAMPLE = ROOT / "examples/c_plugin"


def test_c_plant_regulates_and_cleans_up(make_sim):
    sim = make_sim(EXAMPLE / "thermal_c.yaml")
    build_dir = sim.plant._dir
    assert build_dir.is_dir() and ROOT not in build_dir.parents
    sim.set_output(True)
    rows = sim.run(40_000)
    assert rows[-1][0] == pytest.approx(60, abs=0.5)
    sim.faults.inject("heater_open", sim.t)
    sim.run(20_000)
    assert sim.sig["heat"] == 0 and sim.sig["temp"] < 45
    sim.close()
    assert not build_dir.exists()
    assert not [p for p in EXAMPLE.iterdir() if p.suffix in (".dll", ".so", ".o")]


def test_compile_error_is_readable(tmp_path):
    (tmp_path / "bad.c").write_text("int oops(", encoding="utf-8")
    with pytest.raises(ConfigError, match="编译失败"):
        CSharedPlant({"source": "bad.c"}, tmp_path)


def test_cli_exports_labelled_csv(tmp_path):
    out = tmp_path / "wave.csv"
    done = subprocess.run([sys.executable, "-m", "virtualplant", "run", "buck_sync", "--time", "0.004",
                           "--fault", "load_step@0.003", "--out", str(out)],
                          capture_output=True, text=True, encoding="utf-8",
                          env=os.environ | {"PYTHONIOENCODING": "utf-8"})
    assert done.returncode == 0, done.stderr
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert "虚拟仿真" in lines[0] and lines[1].startswith("t_s,vout,il")
    assert len(lines) == 2 + 4000
    assert "负载阶跃" in done.stdout
