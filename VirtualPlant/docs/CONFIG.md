# YAML 配置规范

配置在加载时完整校验。未知字段、引用了不存在的名字、数值越界都会报错并指出位置。

数字可写成 `22.0e-6` 或 `22e-6`。

## 1. 预设（`presets/*.yaml`）

文件名就是预设名。新增文件后刷新页面即可选择。

```yaml
title: 我的对象
description: 可选说明
plant: {type: buck_sync, options: {}}
sim: {dt: 1.0e-6, time_scale: 0.02, sample_every: 1, seed: 1}
params: {...}
sensors: {...}
controllers: [...]
inputs: {...}
protections: [...]
faults: [...]
roles: {...}
channels: [...]
```

所有**参数**和**信号**共用一个命名空间，不能重名。信号包括对象输出、传感器读数、控制器输出，以及每个控制器的 `<id>_sp`（经过斜坡的设定值）。

### plant

| `type` | 所需参数 | 输入 | 输出 | 故障标志 |
|---|---|---|---|---|
| `buck_sync` | `vin l c esr rds_on dcr fsw r_load i_load ripple` | `duty` | `vout il iout iin` | `high_side_open` |
| `four_switch_buckboost` | 上述参数加 `d_boost_max` | `mod`（0~1 Buck，1~2 Boost） | `vout il iout iin d_buck d_boost` | `boost_low_side_open` |
| `rlc_series` | `r l c r_load` | `v_in` | `v_drive v_c i_l` | 无 |
| `dc_motor` | `vbus ra la ke j b t_load` | `v_cmd` | `speed_rpm ia va torque` | `rotor_locked` |
| `c_shared` | 由 C 源码声明 | 由 C 源码声明 | 由 C 源码声明 | 由 C 源码声明 |

自定义 Python 对象写成 `type: 文件.py:类名`（相对预设文件）或 `包.模块:类名`：

```python
from virtualplant.plants.base import Plant

class Gain(Plant):
    PARAMS, INPUTS, OUTPUTS, FAULTS = ("k",), ("u",), ("y",), ()

    def reset(self): ...

    def step(self, dt, inputs, params, faults):
        return {"y": params["k"] * inputs["u"] * inputs["enable"]}
```

`inputs["enable"]` 是输出开关（0/1），对象必须据此进入安全状态。`params` 已叠加故障漂移。C 对象的接口见 `examples/c_plugin/vp_plant.h`。

预设和插件会执行代码，只使用可信来源的文件。

### sim

| 字段 | 含义 |
|---|---|
| `dt` | 仿真步长（秒）。要看开关纹波，至少取开关周期的 1/10 |
| `time_scale` | 仿真时间 / 真实时间，默认 1 |
| `sample_every` | 每多少步输出一个采样，默认 1 |
| `seed` | 噪声随机种子，相同种子结果可复现 |

### params

```yaml
vin:    {label: 输入电压, value: 24, min: 6, max: 60, step: 0.5, unit: V, group: 工况}
l:      {label: 电感, value: 22.0e-6, min: 2.2e-6, max: 220.0e-6, unit: H, log: true}
ripple: {label: 显示纹波, value: true}
```

除 `value` 外，数字参数必须有 `min` 和 `max`。页面据此生成滑块；布尔值生成开关。`type` 可为 `float`、`int`、`bool`，`log: true` 使用对数滑块。

### sensors

```yaml
vout_meas: {source: vout, gain: 1, offset: 0, noise: 0.002}
```

`source` 是对象输出，`noise` 是高斯噪声标准差。控制与保护应使用传感器读数，这样采样故障才会产生真实后果。

### controllers

按列表顺序执行，前一个的输出可作为后一个的设定值。

```yaml
- {id: v_loop, setpoint: vref, feedback: vout_meas, output: i_ref,
   kp: kp_v, ki: ki_v, kd: 0, tf: 0, min: 0, max: i_max, slew: slew, period: 1.0e-5}
```

- `kp ki kd tf min max slew bias period sync` 可写数字或参数名；写参数名即可在线调节。
- 执行时刻二选一：`period` 是固定周期（秒）；`sync` 是 PWM 频率（Hz），控制器每个开关周期执行一次，并在载波边界采样，相当于 PWM 触发 ADC。
- 对象带开关纹波时请用 `sync`。固定 `period` 与开关周期不成整数倍时，采样会与纹波混叠，出现实际电路没有的低频波动。
- 使用 `sync` 时，改开关频率就改变了控制周期。频率降低后相位裕度变小，增益需要重新整定。
- `tf` 是微分滤波时间常数；`slew` 是设定值斜率（每秒），大于 0 时从当前反馈值开始软启动。
- `closed_loop` 可指定一个布尔参数，为假时直接输出设定值。
- `type` 默认 `pid`，也可写自定义控制器类。

### inputs

把对象输入接到信号或参数：`inputs: {duty: duty_cmd}`。

### protections

```yaml
- {id: ocp, label: 过流保护, signal: il_meas, op: ">", threshold: ocp, delay: 2.0e-5,
   blanking: 0, action: latch}
```

- `op` 为 `>` `>=` `<` `<=`；`threshold` 可写数字或参数名。
- 条件持续超过 `delay` 秒才动作；输出开启后的 `blanking` 秒内不检测。
- `action: latch` 锁存到手动清除；`action: retry` 在 `retry_delay` 秒后自动重启输出。手动关断会取消自动重试。

### roles

给信号或参数起通用别名，供 SCPI 映射使用：`roles: {voltage_set: vref, voltage: vout_meas}`。

默认 SCPI 映射用到的角色：`voltage_set` `current_set` `speed_set` `voltage_limit` `current_limit` `input_voltage` `load_current` `load_resistance` `load_torque`（参数），`voltage` `current` `speed`（信号）。只填物理含义相符的角色，缺少的命令会返回 `-241`，不要拿别的量顶替。

### channels

1 到 8 个通道，同时决定示波器通道和 VOFA+ 推流顺序。`per_div` 和 `position` 是初始每格量程与零点位置（格）。

## 2. 故障（预设中的 `faults`）

```yaml
- id: load_step
  label: 负载阶跃 +3 A
  type: overload
  target: i_load
  value: 3
  trigger: manual
  duration: 0.005
  ramp: 0.001
  pulse: {period: 0.004, duty: 0.5}
```

| `type` | `target` | 字段 | 效果 |
|---|---|---|---|
| `param_drift` | 参数 | `mode`（`scale` 默认 / `add` / `set`）、`value` | 元件值漂移、输入跌落、短路 |
| `overload` | 参数 | 同上，`mode` 默认 `add` | 突发过载 |
| `sensor_bias` | 传感器 | `value`（偏置）、`gain`（比例） | 采样偏置 |
| `sensor_open` | 传感器 | `value`（断线读数，默认 0） | 采样断线 |
| `sensor_stuck` | 传感器 | 无 | 保持最后读数 |
| `sensor_noise` | 传感器 | `value`（标准差） | 附加噪声 |
| `comm_loss` | 协议名，支持 `*` 通配 | `probability`（默认 1） | 丢弃推流帧或命令 |
| `trip` | 保护 id | 无 | 欠压 / 过流等锁存，故障清除前无法解除 |
| `plant_flag` | 对象故障标志 | `value`（默认 1） | 传给对象 `step` 的 `faults` |

通用字段：

- `trigger`：`manual`（默认）、`{at: 秒}`、`{after_enable: 秒}`，或 `{when: {signal: vout, op: ">", value: 4}}`。自动触发每次复位后只触发一次。
- `duration`：持续时间，省略则一直保持到清除。
- `ramp`：从 0 线性增强到完整强度的时间。
- `pulse`：激活期间周期性通断。

以上时间均为仿真时间。故障可以让参数越过 `min` / `max`；对于 `min` 大于 0 的参数，最低保留 `min` 的千分之一，避免除零。

`comm_loss` 作用于 `web` 时只丢波形，不丢 JSON-RPC 命令，否则页面无法清除故障。

自定义故障写成 `type: 文件.py:类名`，继承 `virtualplant.engine.faults.Fault`，实现 `configure` 和 `apply`。

## 3. SCPI 映射（`config/scpi_map.yaml`）

```yaml
identity: "VirtualPlant,{preset},SIMULATED,{version}"
heartbeat: {enabled: true, timeout: 3}
commands:
  - {header: "[SOURce]:VOLTage[:LEVel]", param: "@voltage_set"}
  - {header: "MEASure:VOLTage[:DC]", signal: "@voltage", format: ".4f"}
  - {header: "OUTPut[:STATe]", action: output}
  - {header: "SYSTem:VERSion", text: "1999.0", access: r}
```

**命令头**：大写部分是短写，`[]` 是可省略节点，不区分大小写。不要写问号，查询形式自动支持。

每条命令必须且只能有以下之一：

| 字段 | 作用 |
|---|---|
| `param` | 设定 / 查询参数，支持 `MIN` `MAX` `DEF` |
| `signal` | 查询信号 |
| `text` | 查询时返回固定文本 |
| `action` | 执行内置动作 |

- `param` 和 `signal` 可写实际名字，或 `@角色`。当前预设没有该角色时返回 `-241`。
- `average`：只用于 `signal`，返回最近若干**真实秒**的滑动平均，相当于万用表的积分时间，按时间倍率换算到仿真时间。省略则返回瞬时值，带开关纹波的信号每次读数会明显不同。
- `scale`：SCPI 数值乘以它得到引擎数值，例如命令用毫伏时写 `0.001`。
- `format`：Python 数字格式，默认 `.6g`。
- `access`：`r`、`w` 或 `rw`（默认）。

可用动作：`identify` `clear_status` `reset` `complete` `error` `output` `protection` `param` `fault_inject` `fault_clear` `fault_active` `preset` `time_scale` `heartbeat` `heartbeat_timeout` `heartbeat_enable`。

**数值后缀**：支持 `500mV`、`100mA`、`22uH`、`100kHz`。按 SCPI 惯例 `M` 是毫，`MA` 是兆，`MHZ` 和 `MOHM` 例外为兆。

**复合命令**：`VOLT:PROT 8;:CURR:PROT 9`。分号后没有冒号时先在上一条命令的同级查找，找不到再从根查找。

**心跳**：通过 SCPI 开启输出后，超过 `timeout` 秒（真实时间）没有收到**主控会话**的命令，就关断输出并在错误队列写入 `-365`。

- 主控会话是最后一个执行 `OUTPut ON` 的连接。它的任何命令都算心跳，也可专门发送 `SYSTem:HEARtbeat`。
- 其他连接的命令正常执行，但不算心跳，避免旁路监视掩盖主控掉线。其他连接再次执行 `OUTPut ON` 即接管主控。
- `SYSTem:HEARtbeat?` 返回本连接是否为主控（1 / 0）。非主控发送 `SYSTem:HEARtbeat` 会得到 `-221`。
- 主控断开连接后重连属于新会话，需要重新执行 `OUTPut ON`。每条命令新建一次连接的脚本，请改为保持连接，或用 `SYSTem:HEARtbeat:STATe OFF` 关闭心跳。
- 被 `comm_loss` 丢弃的命令不算心跳。从网页按钮或 JSON-RPC `output.set` 开启的输出不受此限制。

## 4. 服务（`config/server.yaml`）

```yaml
host: 127.0.0.1
default_preset: buck_sync
presets: ../presets
protocols:
  - {name: vofa_tcp, type: vofa, enabled: true, options: {transport: tcp, port: 1347}}
```

| `type` | 选项 |
|---|---|
| `web` | `port`、`allowed_hosts`（额外允许的域名） |
| `vofa` | `port`、`transport`（`tcp` / `udp`）、`frame`（`justfloat` / `firewater`）、`max_rate_hz`、`targets`（UDP 固定目标，如 `["192.168.1.20:1346"]`）、`uplink` |
| `scpi` | `port`、`map` |
| `recorder` | `dir`（存档目录，相对本文件）、`auto`、`window`、`keep_auto`、`metrics` |

每个协议还可单独写 `host`，但命令行 `--host` 只覆盖没有单独指定的协议。同一类型可登记多个实例，只要 `name` 不同；`recorder` 会注册 `record.*` 方法，只能启用一个。

### 调参存档（`recorder`）

- `window` 是真实秒数，乘以预设的 `time_scale` 得到仿真窗口。例如默认 1 秒对应 `buck_sync` 的 20 ms。
- 触发事件：开启输出、注入故障、修改参数。记录未完成时又有新事件，则以最后一次为准；关断输出、复位或切换预设会放弃当前记录。
- 有 `pulse` 故障生效时，改参数后的记录从下一个脉冲开始，只取一个脉冲，便于历次叠加。
- `keep_auto` 是自动存档的保留条数，超出后删除最旧的；手动存档和已“保留”的不受影响。
- `metrics` 是指标函数列表，默认 `[basic]`，扩展方法见 [PROTOCOLS.md](PROTOCOLS.md)。

`basic` 指标：

| 名称 | 含义 |
|---|---|
| `mean` `min` `max` | 整个窗口的平均、最小、最大 |
| `final` | 最后 10% 的平均 |
| `ripple` | 最后 10% 的峰峰值 |
| `over` `under` | 有阶跃时相对阶跃幅度，无阶跃时相对终值；起始值取触发前平均 |
| `settle` | 触发后最后一次超出误差带的时间。误差带取终值的 2%，有阶跃时与阶跃幅度的 5% 取较大者；窗口内未稳定则为空 |

每条存档是两个文件：`<编号>.json`（参数、指标、触发事件）和 `<编号>.csv`（波形，时间以触发事件为零点）。波形最多存 20000 行，超出时等间隔抽取，指标仍按全部采样计算。
