# BenchLog

通用硬件测试归档与对比报告工具，适用于电源、传感器、电机、MCU 等任意电子项目。用 `test_plan.yaml` 定义测试项和派生公式，用手机或电脑录入读数与图片，然后一键生成带图的 Markdown 报告、离线交互 HTML 报告、SVG 偏差图和 AI 看图排错提示词。

- **当前状态**：已完成（自动化测试通过；手机真机拍照与 Tailscale 链路尚未实测）
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)
- **成品示例**：[Markdown 报告](examples/buck_demo/sample/report/report.md)、[AI 排错提示词](examples/buck_demo/sample/report/ai_prompt.md)；交互报告请下载仓库后双击 `examples/buck_demo/sample/report/report.html`

![MOCK DEMO：虚构数据的效率对比图](examples/buck_demo/sample/report/charts/mock_demo_efficiency_values.svg)

> 上图与成品示例均为 **MOCK DEMO 虚构数据**，不是硬件实测。

## 目录结构

```text
BenchLog/
├── pyproject.toml / uv.lock
├── src/benchlog/
│   ├── formula.py      # AST 白名单公式求值
│   ├── plan.py         # test_plan.yaml 解析与校验
│   ├── baseline.py     # 基准 CSV 按工况对齐、偏差计算
│   ├── records.py      # 记录校验、命名与归档
│   ├── charts.py       # SVG 图表
│   ├── report.py       # Markdown / HTML / 排错提示词
│   ├── server.py       # 本地 HTTP 服务（标准库）
│   └── cli.py          # 命令行
├── web/                # 零构建离线录入页面
├── examples/buck_demo/ # MOCK DEMO 虚拟示例，sample/ 是已生成的成品
└── tests/
```

## 快速启动

在 `BenchLog` 目录下运行。唯一的运行依赖是 PyYAML。

```powershell
uv sync
```

跑通完整示例（加载配置、HTTP 上传、计算、归档、出报告）。结果写入 `examples/buck_demo/output/`，也可以在命令后加一个目录来指定位置：

```powershell
uv run python examples/buck_demo/run_demo.py
```

打开录入页面，然后访问 <http://127.0.0.1:8780/>：

```powershell
uv run benchlog serve examples/buck_demo/test_plan.yaml
```

运行测试：

```powershell
uv run pytest
```

录入页测试使用本机 Edge 或 Chrome 的无头模式；找不到浏览器时会跳过，可用环境变量 `BENCHLOG_BROWSER` 指定程序路径。

修改示例数据或报告样式后，请重新生成成品示例：

```powershell
Remove-Item -Recurse examples/buck_demo/sample
uv run python examples/buck_demo/run_demo.py examples/buck_demo/sample
Remove-Item -Recurse examples/buck_demo/sample/reports
uv run benchlog report examples/buck_demo/test_plan.yaml --workspace examples/buck_demo/sample --out examples/buck_demo/sample/report
```

### 三分钟演示

1. 运行 `run_demo.py`，打开生成的 `report.html`：看“摘要”里的工况覆盖、超范围项和最大偏差。
2. “对比量”选“输出纹波峰峰值”：24 V / 3 A 明显偏离两个基准，悬停可看数值。
3. 在“记录明细”对照同工况的两次记录：长地线有振铃，换接地弹簧后纹波从 81.8 mV 降到 32.8 mV。
4. 打开 `ai_prompt.md`：图片、工况、读数和偏差已经整理好，可以连同图片交给 AI。
5. 启动录入页，现场填一条记录，看派生值和偏差实时变化。

**用于简历或答辩时，请说明这是工具功能演示，数据为虚构；不要把示例中的效率、纹波写成项目实测成果。** 要展示真实成果，请用自己的计划和 `measured` 数据生成报告。

示例中的读数、图片和“仿真”曲线全部是虚构的，均标为 `MOCK DEMO`。示例计划设置了 `mock_demo: true`，会拒绝归档其他来源的数据。

## 命令行

| 命令 | 作用 |
| --- | --- |
| `benchlog validate PLAN` | 检查计划与基准 CSV |
| `benchlog add PLAN ...` | 归档一条记录 |
| `benchlog import PLAN FILE.json` | 批量归档；任何一条无效则全部不导入 |
| `benchlog list PLAN` | 列出归档记录并检查图片完整性 |
| `benchlog report PLAN` | 生成报告，可用 `--source-type measured` 筛选来源 |
| `benchlog prompt PLAN [--record ID] [--out FILE]` | 输出 AI 看图排错提示词 |
| `benchlog serve PLAN` | 启动录入网页 |

归档一条记录的例子：

```powershell
uv run benchlog add my_plan.yaml --condition full-load --source-type measured --set Vin=12.02 --set Vout=4.98 --image scope=C:\pics\ripple.png --tag 首测 --notes "20 MHz 带宽限制"
```

- `--source-type` 必填，没有默认值。
- `--image` 可写成 `scope=路径`、`photo=路径` 或 `other=路径`，可重复使用。
- `--date YYYY-MM-DD` 用于补录以前的测试。
- 保存提示词请用 `prompt --out 文件`，不要用 `>` 重定向：中文 Windows 重定向会把 `µ`、`²` 等字符变成 `?`。
- `import` 中途失败（如磁盘已满）时，会撤销本次已写入的记录，可以直接重试。
- `import` 的文件格式见 [submissions.json](examples/buck_demo/mock_inputs/submissions.json)，图片路径相对于该 JSON 文件。

## 用手机通过 Tailscale 录入

1. 电脑和手机都安装 Tailscale，并登录同一个 tailnet。
2. 在电脑上设置访问码。它只存在于当前 PowerShell 窗口，请换成自己的：

   ```powershell
   $env:BENCHLOG_ACCESS_CODE = Read-Host "访问码"
   ```

3. 查看电脑的 Tailscale 地址（形如 `100.x.y.z`）：

   ```powershell
   tailscale ip -4
   ```

4. 启动服务：

   ```powershell
   uv run benchlog serve my_plan.yaml --host 0.0.0.0
   ```

   若只想让 Tailscale 设备访问，把 `0.0.0.0` 换成上一步的地址，这样同一 Wi-Fi 下的其他设备连不上。

5. Windows 防火墙首次询问时，只允许“专用网络”。
6. 手机浏览器打开 `http://100.x.y.z:8780/`，用户名任意，密码填访问码。
7. 选工况和数据来源，拍照，填读数，然后提交。键盘的回车键只会跳到下一项，不会提交。

服务启动后不会重新读取计划和基准。修改 `test_plan.yaml` 或基准 CSV 后，请重启服务并刷新手机页面。

安全说明：

- 不设访问码也能启动，但能连到该端口的任何设备都可以查看和提交记录。
- 服务本身是 HTTP。Tailscale 链路自带加密；普通局域网没有，访问码和数据会明文传输。
- 不要把端口映射到公网。
- 通过服务打开的报告只允许运行 BenchLog 自带的脚本。升级后旧报告的筛选可能失效，重新生成或双击本地文件即可。
- 服务只接受 IP、单段主机名、`*.ts.net` 和 `*.local` 访问；其他域名需用 `--allow-host` 添加。
- 手机照片可能带有 GPS 等 EXIF 信息，BenchLog 会原样保存。分享归档前请自行清除，或在手机上关闭相机定位。
- 不支持 HEIC，iPhone 可在“设置 → 相机 → 格式”中选“兼容性最佳”。

## 测试计划格式

完整示例见 [test_plan.yaml](examples/buck_demo/test_plan.yaml)。

```yaml
project: {id: my-board, name: 我的板子, description: 可选, mock_demo: false}

fields:
  - {key: Vin, label: 输入电压, unit: V, required: true, range: [10, 14], compare: false}
  - {key: Vout, label: 输出电压, unit: V, range: [4.9, 5.1], hint: 在输出电容处测量}
  - {key: probe, label: 探头, type: choice, choices: [1X, 10X]}
  - {key: serial, label: 板号, type: text, keep: true}
  - {key: instruments, label: 仪器, type: text, keep: true}

derived:
  - {key: ratio, label: 变比, formula: "Vout / Vin", range: [null, 0.5]}

conditions:
  - {id: full-load, label: 满载, params: {Vin_set: 12, Io_set: 3}}

baselines:
  - id: spice
    label: LTspice 仿真
    source_type: simulation      # simulation / calculation / mock_demo
    path: baseline/sim.csv       # 相对于计划文件
    key: [Vin_set, Io_set]       # 省略则使用 CSV 的 condition 列匹配工况 id
    columns: {Vout: V(out)}      # 列名与字段 key 不同时才需要

tags: [首测, 复测]
```

- **字段**：`type` 为 `number`（默认）、`text` 或 `choice`。`range` 只用于提示，超出仍可归档。
- **`compare: false`**：不与基准比较，适合输入电压这类设定量。
- **`keep: true`**：录入页提交后保留该项，适合板号、仪器这类整场不变的信息。只能用于文本和选项，读数不能保留，以免上一条的数值混入下一条。
- **公式**：支持 `+ - * / **`、括号、`abs sqrt exp ln log10 min max` 和 `pi`，可引用数值字段和其他派生量。其他语法在加载时就会被拒绝。
- **工况顺序**：即图表横轴的顺序。
- **基准 CSV**：UTF-8，表头可写单位，如 `Vout [V]` 或 `Vout (V)`；单位与计划不一致会报错，不做换算。输入齐全时，会用同一公式补算基准的派生量。
- **YAML 引号**：`no`、`on`、`123` 这类 id 需要加引号，否则 YAML 不会把它们当字符串。

偏差 = 记录值 − 基准值；百分比 = 偏差 ÷ |基准值| × 100%。基准为 0 时不计算百分比。

## 归档与报告

默认写入计划文件旁的 `output/`，可用 `--workspace` 更改：

```text
output/
├── archive/
│   ├── 2026-01-15_my-board_full-load_001.json
│   └── 2026-01-15_my-board_full-load_001_img01.png
└── reports/2026-01-15_143000/
    ├── report.md
    ├── report.html
    ├── ai_prompt.md
    └── charts/*.svg
```

- 报告开头的“摘要”由归档数值自动统计，**不代表合格判定**。
- 需要 PDF 时，在浏览器中打开 `report.html` 并打印；先用页面上方的筛选项选好内容，打印只包含选中的部分。
- 仓库的 `.gitignore` 忽略 `output/`。**真实测试数据需要自行备份**，或用 `--workspace` 指到别处。
- 报告用相对路径引用 `archive/` 中的图片，移动时请连同整个工作区一起移动。
- 同日同工况重复提交时序号递增，不会覆盖旧记录。
- 图片保存原始文件和 SHA-256；缺失或被改动时，报告会提示。
- 基准文件只读，报告中列出它的 SHA-256。
- 读数按录入值显示（最多 12 位有效数字），派生值显示 6 位；JSON 中保存完整数值。
- 没有修改或删除功能。录错时请在 `archive/` 中手动删除该编号的 JSON 和图片，再重新录入。

### 归档后又改了测试计划

归档文件不会被改写。报告、`list` 和录入页会提示以下变化，并这样处理旧记录：

| 计划的改动 | 对旧记录的处理 |
| --- | --- |
| 修改单位 | 略去该值以及由它算出的派生值，不做换算；改回原单位即可恢复 |
| 删除工况，或修改已有的工况参数 | 仍列出读数，但不参与基准对比和图表 |
| 给工况新增参数 | 仍列出读数，但不参与基准对比：旧记录当时的该参数未知。新条件请新建工况 id，不要改旧工况 |
| 修改公式 | 沿用归档时算出的值 |
| 删除字段 | 报告不显示该字段 |
| 字段由文本改为数值 | 略去该值 |
| 计划改为 `mock_demo: true` | 非 `mock_demo` 的旧记录不计入报告 |

### 提示的含义

以下提示会出现在报告、AI 提示词和录入页中；偏差类提示写在对应的那一行：

| 提示 | 含义与处理 |
| --- | --- |
| 未计入报告，其他记录不受影响 | 该 JSON 损坏，或与计划设置冲突，提示中写明原因。**不要直接删除**，先备份再修正 |
| 不是 BenchLog 记录，已忽略 | `archive/` 中混入了其他程序的 JSON，建议移走 |
| 图片缺失 / 与归档时不一致 / 无法读取 | 读数仍有效，但图片证据不可靠；无法读取通常是文件正被其他程序占用 |
| 偏差（或百分比）超出可表示范围 | 读数与基准相差过于悬殊，多为单位或指数填错 |
| 未画图…超出绘图范围 | 有数值的绝对值大于 1e100 或小于 1e-100（0 除外）；表格中仍显示原值 |

录入页打开时只检查图片是否存在；生成报告或运行 `list` 时才核对图片内容。

## 数据来源

每条记录和每个基准都必须声明 `source_type`，报告按来源分节、分图，不会合并：

| source_type | 报告中的标注 | 可作记录 | 可作基准 |
| --- | --- | --- | --- |
| `measured` | 硬件实测 | 是 | 否 |
| `simulation` | 仿真结果 | 是 | 是 |
| `calculation` | 理论计算 | 是 | 是 |
| `mock_demo` | MOCK DEMO | 是 | 是 |

BenchLog 无法判断来源是否如实填写，由录入者负责。
