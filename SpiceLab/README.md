# SpiceLab

不限电路拓扑的通用 LTspice 自动化实验与参数寻优框架。提供任意 `.cir` 网表和一份 `experiment.yaml`，即可完成参数网格扫描、蒙特卡洛与最坏角分析、控制变量消融，以及自动寻优并吸附 E24/E96 标准值复跑验证。结果输出为单文件离线 HTML 报告、CSV 和 JSON。

- **当前状态**：已完成（4 种模式均已用本机 LTspice 24.0.12 实跑）
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 快速启动

需要 Python 3.11+、`uv` 和 LTspice。唯一的运行时依赖是 PyYAML。

```powershell
uv sync
uv run spicelab check examples\filter_ac\experiment.yaml
uv run spicelab run examples\filter_ac\experiment.yaml
uv run spicelab run examples\buck_tran\experiment.yaml --mode ablation
```

报告位于 `out\<配置所在目录名>\<模式>\report.html`，双击即可打开。同目录还有 `results.csv`、`results.json`，以及出错时的 `failed_logs\`。`out/` 已被 Git 忽略。

| `run` 选项 | 说明 |
|---|---|
| `--mode` | `grid` / `mc` / `ablation` / `optimize` / `all`（默认，运行配置中已有的全部模式） |
| `--ltspice` | LTspice 路径；优先级：命令行 > 配置项 `ltspice` > `D:\LTspice\LTspice.exe` |
| `--workers` | AC 并发数；瞬态网表忽略此项 |
| `--timeout` | 单次仿真超时秒数 |
| `--out` | 输出根目录，默认 `.\out` |
| `--work-root` | 仿真临时目录的上级，默认 `%TEMP%`；也可设环境变量 `SPICELAB_WORK_ROOT` |

退出码：`0` 完成；`2` 配置、网表或路径错误；`3` 某个模式的所有仿真都没有有效结果。

## 示例

| 示例 | 分析 | 模式 | 仿真次数与参考耗时 |
|---|---|---|---|
| [filter_ac](examples/filter_ac/experiment.yaml) 二阶有源低通 | `.ac`，并发 4 | grid、mc、optimize | 551 次，约 3 分钟 |
| [buck_tran](examples/buck_tran/experiment.yaml) 开环同步 Buck | `.tran`，串行 | grid、ablation | 50 次，约 2 分钟 |

Buck 使用理想化开关和二极管，效率**不含**真实 MOSFET 的开关损耗与驱动损耗，只适合比较各因素的相对影响。

## 配置格式

网表要求：待扫的量写成顶层 `.param`，指标写成 `.meas`。SpiceLab 只改写临时副本，不修改源文件。

```yaml
name: 实验名称
netlist: circuit.cir        # 相对本文件
timeout_s: 60
workers: 4                  # 仅对纯 .ac 网表生效
keep_failed_logs: true
params: {Rload: 10}         # 可选：所有仿真共用的固定参数

metrics:                    # name 对应 .meas 名称
  - {name: gain, label: 增益, unit: dB, component: db, min: -1, max: 1, margin: 10%}

grid:                       # 省略 y 即一维扫描
  x: {param: R1, unit: Ω, start: 1k, stop: 100k, num: 11, scale: log}
  y: {param: C1, unit: F, values: [10n, 22n, 47n]}

mc:
  samples: 200
  seed: 1
  params:
    - {param: R1, dist: uniform, tol: 1%}
    - {param: C1, dist: normal, tol: 5%}      # sigma 默认取 tol/3，不截断
  temperature: {min: -40, max: 85, nominal: 27}
  corners: auto             # off / auto / full / sensitivity

ablation:                   # on 省略时沿用网表原值
  factors:
    - {name: ESR, off: {params: {ESR: 1u}}}
    - {name: 寄生电容, off: {remove: [Cpar]}}  # 直接移除元件

optimize:
  variables:
    - {param: R1, min: 1k, max: 100k, snap: E96}   # E6/E12/E24/E48/E96，省略则保持连续
  objectives:
    - {metric: gain, goal: target, target: 0}      # 或 minimize / maximize；可加 weight、scale
  init: lhs                 # 或 random
  init_samples: 20
  max_evals: 60             # Nelder-Mead 求值上限
```

- **数值写法**遵循 LTspice：`M` 是毫，`Meg` 才是兆；支持 `4k7`、`100n`、`1e-6`。
- **判定**：越限为“失效”；满足限值但距限值不足裕量为“临界”；其余为“安全”；没有有效测量为“仿真失败”，计入不良。`margin` 对双边限值按区间宽度计算，对单边限值按限值绝对值计算；`margin_abs` 可直接给绝对裕量。
- **约束**：寻优时所有指标的 `min`/`max` 都作为约束，以惩罚项计入代价。
- **复数分量** `component`：`auto`（默认）、`mag`、`db`、`deg`、`re`、`im`。
- **最坏角**：`full` 遍历全部上下限组合；`sensitivity` 先逐一扰动再构造极值角，适合参数较多且响应单调的情况；`auto` 在组合数不超过 `max_full_corners`（默认 64）时用 `full`。
- **消融**：“逐一关闭”是完整模型减去关闭该项的结果，用于排序；“逐一开启”是仅开启该项减去理想模型。两者差别大说明因素间有交互。
- **标准值吸附**：每个变量取最近的 2 个标准值，组合后逐一复跑（最多 64 组），选代价最低者；报告同时列出“逐一就近取整”供比较。

## 仿真注意事项

- 只有纯 `.ac` 网表并发；含 `.tran` 或其他分析的网表一律串行。串行锁只在单个进程内有效，请勿同时启动多个瞬态任务。
- 每次仿真使用独立临时目录，提取日志后整个删除，包括 `.raw`、`.op.raw`、`.db`。
- 相对路径的 `.include` / `.lib` / `wavefile` 会递归复制到临时目录；网表自带的 `.step` 会在副本中移除并提示。
- LTspice 不允许 0 Ω 电阻，消融时用极小值代替。
- AC 分析中不要写 `.meas AC x MAX db(...)`：LTspice 比较的是复数模，结果并非最大增益。请写 `MAX mag(...)` 并设 `component: db`，否则会收到警告。
- 峰峰值类指标对最大步长敏感。Buck 示例用 10 ns 步长时，死区会表现出约 1.4 mV 的虚假纹波影响，2 ns 时降到 0.01 mV 以下。比较微小差异前请先减小步长确认结果收敛。

## 目录结构

```text
SpiceLab/
├── pyproject.toml / uv.lock
├── src/spicelab/
│   ├── units.py          # SPICE 数值与 E 系列吸附
│   ├── netlist.py        # 网表解析、改写与依赖复制
│   ├── logparse.py       # .log / .meas 解析
│   ├── runner.py         # 隔离执行、串行/并发调度与清理
│   ├── config.py         # experiment.yaml 校验
│   ├── experiment.py     # 指标判定与结果缓存
│   ├── modes/            # grid / mc / ablation / optimize
│   ├── report.py         # HTML / CSV / JSON 输出
│   ├── assets/           # 报告模板、样式与脚本
│   └── cli.py
├── examples/             # filter_ac、buck_tran
└── tests/
```

## 测试

```powershell
uv run pytest
```

端到端测试会调用真实 LTspice，并把 RC 电路结果与理论值对照；未安装时自动跳过，可用环境变量 `SPICELAB_LTSPICE` 指定路径。其余测试使用 MOCK 执行器，其报告标注为“MOCK 演示”，不会标为仿真结果。测试临时文件位于已忽略的 `.tmp/`。
