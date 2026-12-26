# BOMGuard

通用硬件 BOM 与工程静态检查工具（类似硬件界的 ESLint）：检查阻容值与料号冲突、缺失采购信息、降额风险，并审计两版工程的差异。

- **当前状态**：已实现，自动化测试通过；`.epro2` 读取为**实验性**，未用真实工程验证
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

| 参数 | 作用 |
|---|---|
| `--rules <file>` | 覆盖内置默认规则，只需写要改的键 |
| `--rails <file>` | 提供电源轨/器件应力，启用 R3（仅 `check`） |
| `--html <file>` | 输出单文件离线 HTML 报告 |
| `--all` | 终端同时列出绿色与未核查项 |

退出码：`0` 没有红色项，`1` 有红色项，`2` 输入或配置错误。

## 输入格式

- **CSV / TSV / XLSX**：自动识别编码、分隔符、表头行和常见列名（Altium、KiCad、立创 EDA）。列名特殊时在 `input.columns` 中覆盖。不支持旧版二进制 `.xls`。
- **`.epro2`（实验性）**：读取位号、标称值、封装、料号、商城编号，以及 PCB 焊盘网络。实现依据是公开资料的二手摘要，没有对照官方规范原文或真实工程；读不懂的内容会列在报告的“输入提示”中。使用时请与官方导出的 BOM 核对器件数量。旧版 `.epro` 不支持，请导出 BOM。

## 规则

| 规则 | 内容 |
|---|---|
| R1 | 图面阻容值与厂家料号编码、商品描述是否一致 |
| R2 | 缺料号/商城编号/封装/标称值/位号，位号重复，编号格式异常 |
| R3 | 电容耐压、保险丝电流与电压、按位号声明的其他器件（理论计算） |
| R4 | 新增/删除器件，封装、阻容值、料号、商城编号、贴装状态变化（`diff`） |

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

[rules/rails.example.yaml](rules/rails.example.yaml) 为虚构示例。可按网络声明电压/电流（输入需含网络信息），也可按位号声明（适合普通 CSV BOM）。电容另一端网络未定义时按 0V 估算，且不会判为通过。

## 已知边界

- 内置料号规则整理自公开的商品信息与料号说明摘要，未逐条对照数据手册原文；未收录的料号显示为未核查。
- R3 阈值是工程经验起点，需按项目规范调整；不考虑温度、纹波和直流偏压。
- `.epro2` 不从原理图连线推导网络；一个工程含多块板时，相同位号会报重复。
- 测试夹具全部是合成数据（MOCK）。

## 目录结构

```text
BOMGuard/
├── pyproject.toml
├── rules/
│   ├── rules.yaml              # 默认规则（带注释）
│   └── rails.example.yaml      # 电源轨示例
├── src/bomguard/
│   ├── adapters/               # epro2.py、tabular.py
│   ├── rules/                  # value_match(R1) sourcing(R2) derating(R3) diff(R4) custom
│   ├── values.py               # 阻容值与额定值解析
│   ├── partnumber.py           # 按 YAML 规则解码料号
│   ├── config.py  model.py  cli.py  report.py
│   ├── default_rules.yaml      # 与 rules/rules.yaml 相同，由测试保证一致
│   └── report_template.html
└── tests/                      # 合成夹具与 pytest
```
