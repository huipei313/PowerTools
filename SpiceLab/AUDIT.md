# SpiceLab 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试（未修改任何源码或测试）
> 目标：供 CC 核对已修 P1 项并逐条复现修复剩余项。

## 1. 当前工作区快照

- **Git 差异**：16 个已修改文件（`+585 / -66`），另有新增未跟踪文件 `tests/test_browser.py`、`tests/test_interrupt.py`。
- **实跑验证**：`uv run pytest -q --tb=short`：**140 passed in 65.68s**（`EXIT=0`）。
- **上一轮 P1 修复核验（已落实到磁盘）**：
  - LTspice 多途径自动探测与显式路径强校验：`src/spicelab/runner.py#L76-L99`。
  - Ctrl+C 取消与子进程回收：`src/spicelab/runner.py#L117-L133,L177-L197`。
  - `_SERIAL_LOCK` 串行瞬态保护与默认 `threads=1`：`src/spicelab/runner.py#L26,L156,L171`。
  - 多编码日志解码与 `µ/μ -> u` 转换：`src/spicelab/netlist.py#L46-L62`。
  - `.meas WHEN` 位置返回值识别与致命错误分类：`src/spicelab/logparse.py`、`src/spicelab/runner.py#L221-L231`。
  - HTML `</script>` 注入转义与 Excel 锁定 CSV 另存回退：`src/spicelab/report.py#L51-L55,L92-L99`。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `SL-P1-01` | P1 | 部分成立，已修 | `src/spicelab/netlist.py#L14-L16,L294-L320` | `_INCLUDE` 正则吞入 `.lib <file> <SECTION>` 的节名，导致库文件定位与拷贝失败；缺路径越界提醒 |
| `SL-P1-02` | P1 | 成立，已修 | `src/spicelab/netlist.py#L266-L267` | `.options temp={...}` 含空格花括号表达式被 `\S+` 截断成非法语法，或残留空 `.options` 行 |
| `SL-P1-03` | P1 | 不成立 | `src/spicelab/modes/optimize.py#L84-L96` | `snap_candidates()` 执行 `math.log(c / value)`，当吸附变量 `low <= 0` 且 `value <= 0` 时崩溃 |
| `SL-P1-04` | P1 | 成立，已修 | `src/spicelab/report.py#L67-L84` | `_write_csv()` 未中和文本列（`tag`/`message`/字符串参数）的 Excel 公式注入前缀 |
| `SL-P2-01` | P2 | 仅改文档 | `src/spicelab/runner.py#L21`, `README.md` | 含本机默认路径回退 `DEFAULT_LTSPICE = r"D:\LTspice\LTspice.exe"`（需在文档说明属可选回退） |
| `SL-P2-02` | P2 | 成立，已修 | `README.md`, `../README.md#L11` | 根 README 仍写 `91 项测试通过`，与实跑 `140 passed` 不同步 |

## 3. 剩余问题详情（供 CC 逐条复现修理）

### SL-P1-01：`.lib model.lib SECTION` 节名被正则一并吞入文件名
- **级别**：P1 | **状态**：部分成立，已修
- **地址**：`src/spicelab/netlist.py#L14-L16`、`src/spicelab/netlist.py#L294-L320`
- **根因**：`_INCLUDE = re.compile(r"^(\s*\.(?:inc\w*|lib\w*|loadbias)\s+)(\"[^\"]+\"|'[^']+'|[^;\r\n]+?)(\s*(?:;.*)?)$", re.IGNORECASE)` 将未加引号的 `.lib model.lib TT` 整段 `"model.lib TT"` 作为 `group(2)` 传给 `resolve()`，`_find_file()` 找不到名为 `"model.lib TT"` 的文件，库文件不会被拷贝到临时 `work_dir`，LTspice 报错无法打开库。同时 `_find_file()` 对 `../../` 或绝对路径未加提示或边界说明。
- **最小复现**：构造含 `.lib mylib.lib TYP`（同目录存在 `mylib.lib`）的网表，调用 `materialize()`，检查 `work_dir` 中未生成 `dep0_mylib.lib` 且 `.lib` 行未被改写。
- **修复方向**：为 `.lib` 单独解析可选的尾随 section token（保留 section 原样在改写后的引号文件名之后，即 `.lib "dep0_mylib.lib" TYP`）；若引用路径解析在 `source_dir` 之外，在 `warnings` 中显式提示（保留可用性，或提供禁用选项）。
- **CC 结论（2026-12-27）**：LTspice 24.0.12 实测：示例写法 `.lib x.lib TT` 与建议的双引号写法 `.lib "x.lib" TT` 均被 LTspice 自身拒绝，只有单引号写法 `.lib 'x.lib' TT` 有效，而它确实被 SpiceLab 改坏，已修。前两种写法改为给出警告。未对源目录之外的路径加提示：`../models/x.lib` 是常见用法，文件只读取并复制到临时目录，用完即删。
- **跟踪**：`[x] CC复现确认（部分成立）` / `[x] 已修复` / `[x] 回归测试通过`

### SL-P1-02：`.options temp={25 + 5}` 正则替换损坏花括号表达式
- **级别**：P1 | **状态**：成立，已修
- **地址**：`src/spicelab/netlist.py#L266-L267`
- **根因**：`re.sub(r"\btemp\s*=\s*\S+", "", item.text, flags=re.IGNORECASE)` 以 `\S+` 截取参数值，遇到含空格的表达式 `.options temp={25 + 5}` 会被改写为非法 `.options  + 5}`；若整行仅有 `.options temp=25`，替换后残留裸 `.options`。
- **最小复现**：对含 `.options temp={25 + 5}` 的网表调用 `netlist.render(temperature=85)`，检查输出行变成 `.options  + 5}`。
- **修复方向**：改为识别 `{...}`、`(...)` 或引号包裹的完整 token（匹配 `\{[^}]*\}|\S+`），若剔除后 `.options` 后无剩余选项则注释整行（`* [SpiceLab] replaced: ...`）。
- **CC 结论（2026-12-27）**：花括号与单引号表达式均按完整 token 处理；剩余为空的 `.options` 改为注释行（实测裸 `.options` 对 LTspice 无害，仅为整洁）。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### SL-P1-03：`snap_candidates()` 在 `value <= 0` 时 `math.log(c / value)` 崩溃
- **级别**：P1 | **状态**：不成立
- **地址**：`src/spicelab/modes/optimize.py#L84-L96`、`src/spicelab/config.py`
- **根因**：`choices` 与 `value` 经 `abs(math.log(c / value))` 计算对数距离，若配置中某带 `snap: e24`/`e96` 的变量允许 `low <= 0` 且寻优结果 `value <= 0`（或 `c <= 0`），直接抛出 `ZeroDivisionError` 或 `ValueError: math domain error`。
- **最小复现**：在优化配置中设置 `low: 0, high: 10, snap: e24` 并以 `value = 0` 调用 `snap_candidates()`。
- **修复方向**：在 `config.py` 校验阶段强制要求启用 `snap` 的变量满足 `low > 0`，并在 `snap_candidates()` 内补充显式防御断言。
- **CC 结论（2026-12-27）**：配置校验原本就拒绝带 `snap` 且 `min <= 0` 的变量（线性、对数刻度均已测），正常流程到不了该处；绕过配置直接调用时抛出含义明确的 `ValueError`，不是 `ZeroDivisionError`。仅补回归测试锁定该行为。
- **跟踪**：`[x] CC复现确认（不成立）` / `[ ] 无需修复` / `[x] 回归测试通过`

### SL-P1-04：CSV 导出未防 Excel 公式注入
- **级别**：P1 | **状态**：成立，已修
- **地址**：`src/spicelab/report.py#L67-L84`
- **根因**：`_write_csv()` 直接写出 `tag`、`message`、字符串参数等文本列。若其中某字符串以 `=`、`+`、`-`、`@` 开头（例如来自 LTspice 错误日志或用户 tag），在 Excel 中打开会被解析为公式。
- **最小复现**：令某条记录的 `message` 为 `"=cmd|' /C calc'!A0"` 或 `tag` 为 `"+1+1"`，调用 `_write_csv()` 检查单元格原样落盘。
- **修复方向**：对非纯数值字符串列增加前置 `'` 中和函数（仅在字符串以 `=+-@\t\r` 开头时加前缀，不影响数字列与正常测量负值）。
- **CC 结论（2026-12-27）**：以 `= + - @ \t \r` 开头的文本前加 `'`，数值（含负数）不变。报告页内的“导出 CSV”原本已有防护。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### SL-P2-01：本机默认 LTspice 路径常量
- **级别**：P2 | **状态**：仅改文档
- **地址**：`src/spicelab/runner.py#L21`、`README.md`
- **根因**：`DEFAULT_LTSPICE = r"D:\LTspice\LTspice.exe"` 为个人机器常见路径（已存在环境变量/注册表/PATH/标准目录探测回退）。
- **修复方向**：保留作为可选探测项或改为平台标准默认列表之一，并在 README 明确说明跨平台/其他盘符可通过 `--ltspice` 或 `SPICELAB_LTSPICE` 指定。
- **CC 结论（2026-12-27）**：PROMPT.md 指定了该默认路径，代码保留；README 已说明它只是可选探测位置及其他盘符的指定方法。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复（仅 README）` / `[ ] 不涉及测试`

### SL-P2-02：根 README 测试数量未同步
- **级别**：P2 | **状态**：成立，已修
- **地址**：`README.md`、`../README.md#L11`
- **根因**：根 README 仍写 `91 项测试通过`，当前实跑 `140 passed`。
- **修复方向**：修理完成后更新根 README 与子项目 README。
- **CC 结论（2026-12-27）**：问题属实，经用户同意，根 `README.md` 已改为 `164 项测试通过`（Python 3.11–3.14 实跑）。子项目 README 不写测试数量，无需同步。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[ ] 不涉及测试`

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；依赖精简（PyYAML）；HTML 报告为单文件纯离线原生实现，**零外部 CDN**。
- **版权与隐私**：
  - 未分发 LTspice 可执行文件或受版权保护的第三方器件库。
  - 已追踪文件未发现个人姓名、邮箱、电话或令牌。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。

## 5. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**164 passed in 65.33s**（`EXIT=0`）。Round 1 共 15/18 `[x]`，其余 3 项为不成立/不适用；根 `../README.md#L11` 已更新为 `164`。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `SL-R2-P1-01` | P1 | 待CC复现修理 | `src/spicelab/netlist.py#L309-L315` | `materialize()` 用 `latin-1` 解码依赖文件，UTF-16-LE `.inc`/`.lib` 内部的嵌套依赖与 `_MICRO_BYTES` 被静默漏拷漏改（**已实测复现**） |

### SL-R2-P1-01：`materialize()` 静默漏拷 UTF-16-LE `.inc`/`.lib` 嵌套依赖
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/spicelab/netlist.py#L309-L315`
- **根因**：`materialize()` 直接以 `raw.decode("latin-1")` 读取被引用 `.inc`/`.lib` 文件并扫描嵌套指令及 `_MICRO_BYTES`。LTspice 24 在 Windows 上常生成 UTF-16-LE 编码的文件，按 `latin-1` 解码后每个 ASCII 字符间夹杂 `\x00`，导致正则无法匹配嵌套 `.inc`/`.lib` 指令，二级依赖文件不会被拷入临时工作目录。
- **最小复现**（已实测）：构造 UTF-16-LE 编码的 `mylib.lib`（内容 `.inc sub.inc\nC1 a b 10µ\n`）及同目录 `sub.inc`，调用 `materialize()` 后 `work_dir` 仅含 `['dep0_mylib.lib', 'run.cir']`，遗漏 `sub.inc`。
- **修复方向**：读取依赖文件时先做编码探测（检查 UTF-16 BOM 或偶/奇位 NUL 字节，按 `utf-16-le` 解码）后再解析嵌套指令与重写微符号（并保持与写回编码一致或统一转为 UTF-8/ASCII 兼容格式）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
