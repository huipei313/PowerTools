# 病例格式

每个病例是一个 `.yaml`、`.yml` 或 `.json` 文件。字段、类型和取值范围的唯一定义是 [schema.json](schema.json)，Python 校验器和网页都读取它。本文说明各字段的含义和 `schema.json` 表达不了的规则。

所有内置病例都是教学模拟，读数由电路关系推算。`synthetic: true` 是必填项，不接受其他值。

## 顶层字段

| 字段 | 含义 |
|---|---|
| `schema` | 固定为 `1` |
| `id` | 唯一标识，用于保存进度。不要在其中透露答案 |
| `title` / `domain` | 标题与领域，提交前可见，只写现象 |
| `difficulty` | 1 ~ 5 |
| `budget` | 测量步数预算，不能少于关键证据的数量 |
| `symptom` / `facts` | 故障现象与已知条件，提交前可见 |
| `topology` | 电路拓扑 |
| `instruments` | 四种仪器的读数，至少提供一种 |
| `hazards` | 危险操作规则，可以是空列表 `[]` |
| `options` | 可选的根因（至少 3 个）与整改措施（至少 2 个） |
| `scoring` | `cause`、`fix`、`evidence`、`efficiency` 四项权重，合计 100 |
| `answer` | 答案与复盘，提交后才揭晓 |

## topology

```yaml
topology:
  size: [960, 500]
  nodes:
    - {id: VOUT, label: VOUT 5V, at: [300, 100], path: [[200, 100], [400, 100]]}
    - {id: GND, at: [300, 400], path: [[100, 400], [400, 400]], ground: cold}
  components:
    - {id: R1, kind: resistor, at: [400, 250], rot: 90, value: 10k, info: 说明文字, pins: {a: VOUT, b: GND}}
```

- **节点**：`at` 是测试点位置，`path` 是该网络的走线。`at` 必须落在 `path` 上。省略 `path` 时，节点就是一个点。
- **连线**：自动生成。每个引脚连到所属节点走线上最近的点，不需要手写。
- **`ground`**：`cold` 为冷地，`earth` 为大地，`hot` 为非隔离热地。不写表示它不是地。
- **`value` / `info`**：提交前可见，只写设计标称值，不要写实际装错的值。
- **`label_side`**：标签被遮挡时，用 `left`、`right`、`top`、`bottom` 调整。

元件以 `at` 为中心，`rot` 顺时针旋转。`rot: 0` 时的引脚偏移如下：

| `kind` | 引脚 |
|---|---|
| `resistor` `capacitor` `inductor` `fuse` `switch` `load` | `a` (-40, 0)，`b` (40, 0) |
| `diode` `led` | `a` (-40, 0)，`k` (40, 0) |
| `source` | `p` (-40, 0)，`n` (40, 0) |
| `nmos` | `g` (-40, 0)，`d` (20, -40)，`s` (20, 40) |
| `pmos` | `g` (-40, 0)，`s` (20, -40)，`d` (20, 40) |
| `opamp` | `inp` (-50, 20)，`inn` (-50, -20)，`out` (50, 0)，`vp` (0, -40)，`vn` (0, 40) |
| `transformer` | `p1` (-40, -40)，`p2` (-40, 40)，`s1` (40, -40)，`s2` (40, 40) |
| `ic` | 由 `size: [宽, 高]` 与 `sides` 决定，见下 |

`ic` 是通用方框，可表示芯片、模块、线缆等。`sides: {left: [A, B], right: [C]}` 中，每条边的引脚均匀分布，端点在边框外 15 处。

## instruments

### dmm 万用表

```yaml
dmm:
  dcv:
    - ref: GND
      values: {VCC: 5.0, OUT: 3.6}
      jitter: {OUT: 0.2}       # 可选，显示为读数跳动
  ohm:
    - {a: VCC, b: GND, ohms: 12000}
    - {a: VCC, b: OUT, ohms: null}   # null 表示 OL
```

- 直流电压按“电位组”填写。组内任意两点的读数由引擎相减得到；不同组之间没有读数，用来表示隔离。
- `ohm` 同时供电阻档和通断档使用，低于 40 Ω 时蜂鸣。请填断电在线读数，要计入并联支路。

### scope 示波器

```yaml
scope:
  probes: [long_clip, spring, diff]
  waves:
    - {node: OUT, ground: GND, window: 1.0e-3, trigger: 可选说明, wave: {type: dc, level: 5}}
```

- `long_clip` 是普通长地线夹，`spring` 是短地弹簧，两者的地线都等于大地。`diff` 是差分探头。
- `window` 是全屏时间，单位为秒。
- 地环路振铃由引擎按边沿快慢和地线电感计算，不要写进波形。
- 两端都是静态节点时，会用 `dcv` 电位差显示为直线。只要有一端定义过波形，就必须为这一对 `node` 与 `ground` 单独写波形，引擎不会自动相减，会提示没有数据且不计步。
- 所有波形都可以加 `unit: A`（默认 `V`）和 `noise`（噪声幅度）。

| `type` | 用途 | 主要参数 |
|---|---|---|
| `dc` | 直流 | `level` |
| `ripple` | 纹波与开关尖峰 | `level` `pp` `freq` `phase` `spike` `edge_ns` |
| `sine` | 正弦与削顶 | `offset` `amp` `freq` `clip_high` `clip_low` |
| `oscillation` | 自激振荡 | `level` `amp` `freq` `envelope_freq` |
| `pwm` | 方波与 LC 振铃 | `low` `high` `freq` `duty` `phase` `edge_ns` `ring_freq` `ring_amp` `ring_tau` |
| `miller` | 带米勒平台的栅压 | `low` `high` `plateau` `freq` `duty` `t_rise` `t_plateau` |
| `gate_bump` | 被 dv/dt 顶起的栅压 | `low` `high` `freq` `duty` `tau` `bump` `bump_phase` `bump_tau` |
| `hiccup` | 打嗝保护 | `level` `period` `on_time` `rise` `fall_tau` |
| `ramp` | 电流斜坡与磁饱和尖峰 | `freq` `duty` `start` `peak` `knee` `sat_peak` `lead_spike` |
| `pwl` | 任意折线 | `points: [[秒, 值], ...]` `period` |
| `i2c` | I2C 帧，可表现上升沿过慢和无应答 | `line` `bytes` `freq` `high` `low` `rise_tau` `ack` |
| `uart` | UART 帧，可表现电平偏移和停止位错误 | `bytes` `baud` `high` `low` `edge_ns` `bad_stop` |

### thermal 热像仪与 psu 限流电源

```yaml
thermal: {ambient: 25, spots: [{component: Q1, temp: 96}]}
psu:
  node: VIN
  voltage: 12
  limits:       # 至少两档，按 amps 递增
    - {amps: 0.1, volts: 3.2, current: 0.1, mode: CC, observe: 提交前可见的现象描述}
    - {amps: 1, volts: 12, current: 0.3, mode: CV, observe: 现象描述}
```

## hazards

```yaml
hazards:
  - id: hot-clip
    when: {instrument: scope, probes: [long_clip, spring], grounds: [HGND]}
    effect: trip     # trip 跳闸，alarm 报警
    steps: 2         # 在正常 1 步之外额外消耗的步数
    score: 20        # 扣分
    title: 弹窗标题
    message: 为什么危险，应当怎么做
```

`when` 中写出的条件必须全部满足，按顺序取第一条匹配的规则。

| 仪器 | 可用条件 |
|---|---|
| `scope` | `probes`、`nodes`（探头尖）、`grounds`（接地端） |
| `dmm` | `modes`、`nodes`（任一表笔） |
| `psu` | `limit_min`（限流值大于等于它） |
| `thermal` | 无 |

每个 `hot` 节点都必须有规则覆盖病例提供的每一种普通探头，且该规则不能带 `nodes`，否则校验失败。

## answer

```yaml
answer:
  cause: 根因 id
  fixes: [措施 id]                 # 至少留一个错误的整改选项
  evidence:                        # 关键证据，决定证据得分
    - {instrument: dmm, mode: ohm, node: VOUT, ref: REF, why: 说明}
    - {instrument: scope, node: OUT, ref: GND, probes: [spring], why: 说明}
  why_not: {其他根因 id: 解释}      # 每个错误根因都要解释
  mechanism: |
    物理机制，每行一段
  lessons: [经验]
```

每条证据都必须对应已定义且能安全取得的读数，只有触发危险规则才能拿到的读数不能作为证据。

写选项时注意不要让正确答案总是最长、最具体的那一条，否则玩家不用测量也能猜中。界面会随机打乱选项顺序，但不会掩盖长度差异。

## 支持的 YAML 写法

解析器只接受 YAML 的一个严格子集：缩进的键值与列表、行内 `[]` 和 `{}`、单双引号、`|` 与 `>` 文本块、注释。以下写法会直接报错并给出行号：

- 锚点、别名、标签、多文档、Tab 缩进、重复的键；
- 不同 YAML 版本含义不同的裸值，例如 `yes`、`off`、`012`、`12:30`、日期。需要文本时请加引号；
- 未加引号且包含冒号加空格的文本；行内 `{}` 中未加引号且包含英文逗号的文本。中文标点不受影响；
- 行内 `[]`、`{}` 中跨行的引号文本，以及超过 50 层的嵌套。
