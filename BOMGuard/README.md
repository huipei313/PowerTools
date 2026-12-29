# BOMGuard

通用硬件 BOM 与工程静态检查工具（类似硬件界的 ESLint）：检查阻容值与料号冲突、缺失采购信息、降额风险，并审计两版工程的差异。

- **当前状态**：已实现，自动化测试通过；`.epro2` 读取为**实验性**，用少量真实导出文件做过只读核对，没有官方格式规范可对照
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 安装与运行

在本目录执行（需要 `uv`，Python 3.11+）：

```powershell
uv sync
```

```powershell
uv run bomguard check tests/fixtures/faulty_bom.csv --html report.html
```

```powershell
uv run bomguard check tests/fixtures/clean_bom.csv --rails rules/rails.example.yaml --all
```

```powershell
uv run bomguard diff tests/fixtures/clean_bom.csv tests/fixtures/v2_bom.csv --html diff.html
```

```powershell
uv run pytest
```

## 演示

一条命令生成三份报告，写入 `out/`（不进入 Git）：

```powershell
uv run python examples/run_demo.py
```

| 报告 | 内容 |
|---|---|
| `out/demo_v1.html` | 没有植入错误的 V1 |
| `out/demo_v2.html` | V2：料号买错、封装焊不上、耐压不够、一个编号用在两种电容上、缺采购信息、电阻功率超限 |
| `out/demo_diff.html` | V1 与 V2 的改版对比 |

演示数据是 **MOCK**：虚构板卡，错误为人为植入，商城编号为 `MOCK-xxxx`。对外展示时请照此说明，不要说成真实项目的检出结果或硬件实测。

## 使用前必读

**没有红色不等于可以下单。** 报告只覆盖能从文件里读出来的内容，以下各项仍需人工确认：

- 库存、价格、停产状态、最小起订量（本工具不联网）。
- 二极管、钽/电解电容、芯片的极性和 1 脚方向，芯片引脚与封装焊盘的对应关系。
- 电感、二极管、芯片等的参数是否合适：R1 只核对电阻和电容。
- 灰色“未核查”的器件。只有商城编号、没有厂家料号和描述的 BOM（例如嘉立创下单模板），R1 基本无法核对，请导出时加上 `Manufacturer Part` 和 `Description` 列。
- R3 只核对 `rails.yaml` 里声明过的应力，填错或漏填的工作电压查不出来。

典型流程：导出 BOM → `check` 处理红色并逐条看未核查 → 改版后先 `diff` 再对新版 `check` → 人工确认上面各项 → 下单。

| 参数 | 作用 |
|---|---|
| `--rules <file>` | 覆盖内置默认规则，只需写要改的键 |
| `--rails <file>` | 提供电源轨/器件应力，启用 R3（仅 `check`） |
| `--board <名称>` | `.epro2` 含多块板时指定要检查的板卡（名称或编号） |
| `--note <文字>` | 在报告顶部醒目显示的说明，例如 `"MOCK 演示数据"` |
| `--html <file>` | 输出单文件离线 HTML 报告，含结论、生成时间、规则来源和输入文件的 SHA-256 |
| `--all` | 终端同时列出绿色与未核查项 |

退出码：`0` 没有红色项，`1` 有红色项，`2` 输入或配置错误。

## 输入格式

- **CSV / TSV / XLSX**：自动识别编码、分隔符、表头行和常见列名（Altium、KiCad、立创 EDA）。列名特殊时在 `input.columns` 中覆盖。Excel 每次只检查一张工作表，其他含 BOM 表头的表会提示，用 `input.sheet` 指定。列名里的单位（如“额定电流(mA)”）会用于换算，单位矛盾的列不使用并提示。`R1-R4` 会展开；`R1-4` 只在数量列为 4 时展开，否则标黄。引号不配对的 CSV 会直接报错，避免漏读器件。不支持旧版二进制 `.xls`。
- **不贴器件**（DNP、Not Fitted、不贴等）不参与检查，但会在“输入提示”中列出；看不懂的贴装标记按“贴装”处理并提示。
- **`.epro2`（实验性）**：读取位号、标称值、封装、料号、商城编号，以及 PCB 焊盘网络。格式依据是公开资料和少量真实导出文件，没有官方规范原文；读不懂的内容会列在报告的“输入提示”中。使用时请与官方导出的 BOM 核对器件数量。工程含多块板时必须用 `--board` 逐块检查，因为各板位号互相独立。图上清空的商城编号按“缺少”处理，不用器件库里的旧编号填补。旧版 `.epro` 不支持，请导出 BOM。

## 规则

| 规则 | 内容 |
|---|---|
| R1 | 图面阻容值与厂家料号编码、商品描述是否一致；料号对应的贴片尺寸与封装是否相同；料号或描述的耐压是否低于图面要求 |
| R2 | 缺料号/商城编号/封装/标称值/位号，位号重复，编号格式异常，同一商城编号用在不同料号、阻容值或贴片尺寸上 |
| R3 | 电容耐压、保险丝电流与电压、按位号声明的电阻功率（U²/R 或 I²R）和其他器件（理论计算） |
| R4 | 新增/删除器件，封装、标称值（含耐压、精度、功率）、料号、商城编号、额定值、描述、贴装状态变化（`diff`） |

等级：红、黄、绿，以及灰色“未核查”。未核查表示缺少依据，**不等于通过**。

### rules.yaml

[rules/rules.yaml](rules/rules.yaml) 是带注释的完整默认配置，与内置默认值一致。自定义示例：

```yaml
rules:
  R1:
    extra_part_number_patterns:
      - { id: my-brand, kind: resistor, regex: 'ABC\d{4}(?P<code>\d{4})F', code: digits }
  R2:
    supplier_part_regex: 'C\d+'
    severity: { missing_supplier_part: off }
custom_rules:
  - id: NO-0402-CAP
    message: 手工焊接项目不使用 0402 电容
    when: { refdes: '^C\d' }
    forbid: { package: '0402' }
```

### rails.yaml

[rules/rails.example.yaml](rules/rails.example.yaml) 为虚构示例。可按网络声明电压/电流（输入需含网络信息），也可按位号声明（适合普通 CSV BOM）。电容另一端网络未定义时按 0V 估算，且不会判为通过。键或网络名重复（不区分大小写）会报错。电阻、电容和保险丝有多个候选额定值时取最小值；其他器件则要求用 `rated_voltage` / `rated_current` 指定。

电阻只有按位号声明 `voltage_max`（电阻两端压差，不是对地电压）或 `current_max` 才会核查功率。额定功率取自标称值或描述，也可用 `rated_power` 指定；都没有时标未核查，不会仅凭耐压判为通过。

## 已知边界

- 裸数字标称值有歧义（`472` 可能是 472Ω 或 4.7kΩ）：只有次选读法吻合时标黄，不标红。
- `1,000` 按千分位读作 1000；`0,1`、`4,7k` 按小数逗号读。`4,700k` 这类两可的写法只有次选读法吻合时标黄。
- R1 默认容差 0.5%，49.9Ω 与 50Ω 会视为一致，可用 `rules.R1.tolerance` 收紧。
- 只检查 `component_kinds` 中列出的位号前缀；未列出但标称值像阻容的器件，多数会标未核查（磁珠、电感等除外）。
- 描述中有多个数值且只有部分吻合时标未核查，例如“47kΩ 5K/卷”。
- R1 不比较精度和介质；图面或描述涉及交流耐压（如 275VAC）时不比较耐压。
- 封装尺寸只识别常见英制贴片代码；直插、阵列、钽电容壳号和未收录的料号尺寸不检查。
- 同一商城编号的冲突只看厂家料号、阻容值和贴片尺寸；电感等只有标称值不同、又没有厂家料号时查不出来。
- 内置料号规则整理自公开的商品信息与料号说明摘要，未逐条对照数据手册原文；未收录的料号显示为未核查。
- R3 阈值是工程经验起点，需按项目规范调整；不考虑温度、纹波、直流偏压和脉冲功率。
- `.epro2` 不从原理图连线推导网络；工程未同步到 PCB 时没有网络信息，R3 只能按位号声明。
- 测试夹具和演示数据全部是合成数据（MOCK）。

## 目录结构

```text
BOMGuard/
├── pyproject.toml
├── examples/                   # MOCK 演示数据与 run_demo.py
├── rules/
│   ├── rules.yaml              # 默认规则（带注释）
│   └── rails.example.yaml      # 电源轨示例
├── src/bomguard/
│   ├── adapters/               # epro2.py、tabular.py
│   ├── rules/                  # value_match(R1) sourcing(R2) derating(R3) diff(R4) custom
│   ├── values.py               # 阻容值与额定值解析
│   ├── partnumber.py           # 按 YAML 规则解码料号
│   ├── packages.py             # 封装名与贴片尺寸
│   ├── config.py  model.py  cli.py  report.py
│   ├── default_rules.yaml      # 与 rules/rules.yaml 相同，由测试保证一致
│   └── report_template.html
└── tests/                      # 合成夹具与 pytest
```
