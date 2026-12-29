# DebugER 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试（未修改任何源码或测试）
> 目标：供 CC 逐条复现、判断并修复后勾选跟踪。

## 1. 当前工作区快照

- **Git 差异**：21 个已修改文件（`+456 / -102`），另有未跟踪文件 `tests/cdp.py`、`tests/relay_case.yaml`。
- **实跑验证**：
  - `uv run pytest -q --tb=short`：**90 passed in 9.56s**（`EXIT=0`）。
  - `python tools/build_cases.py --check`：**cases_data.js 与病例同步（6 个）**。
- **上一轮状态**：DebugER 待转 CC 修理。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `DBG-P1-01` | P1 | 已修复 | `web/js/store.js#L16-L19`, `web/js/app.js#L99-L106` | `isEntry()` 未校验 `wrong.date` / `wrong.fixed` / `passed`，脏存档导致 `undefined` 与 `NaN` 排序 |
| `DBG-P1-02` | P1 | 不成立 | `web/js/schema.js#L90`, `tools/case_rules.py#L130`, `web/js/app.js#L245,L510` | JS 真值判断 `when.limit_min && ...` / `a.limit` / `e.limit` 与 Python `in` 语义不一致 |
| `DBG-P1-03` | P1 | 已修复 | `web/js/yaml.js#L244-L254,L298` | `flowClosed()` 仅在 `QUOTE_LEAD` 后识别引号，且 `flowScalar()` 缺少 `i < text.length` 越界检查，可致死循环 |
| `DBG-P1-04` | P1 | 已修复 | `web/js/app.js#L35-L46` | `tone()` 未调用 `audio.resume()` 且无 `try/catch`，浏览器音频策略拒绝时可能中断主流程 |
| `DBG-P1-05` | P1 | 已修复 | `web/js/app.js#L117-L148` | `importCase()` 无文件大小上限，大文件可冻结主线程；缺少保留字 ID 回归测试 |
| `DBG-P2-01` | P2 | 待用户决定 | `README.md`, `../README.md#L13` | 根 README 仍写 `67 项测试通过`，与实跑 `90 passed` 不同步 |
| `DBG-P2-02` | P2 | 已修复 | `web/js/waves.js#L238-L246` | `edgeTimes()` 硬上限 `limit = 2000` 会截断高频宽窗波形的边沿峰值检测 |

> **P0 说明**：核心运行时暂未发现 P0 缺陷。**发布卫生提醒**：本地 `.pytest_tmp/` 含测试生成的 Chrome 扩展配置缓存，内有第三方邮箱（`hilongjw@gmail.com`），已被 `.gitignore` 忽略，提交前务必确认未被暂存。

## 3. 问题详情（供 CC 逐条复现修理）

### DBG-P1-01：`localStorage` 存档结构校验不完整导致 UI 异常与排序 `NaN`
- **级别**：P1 | **状态**：已修复
- **地址**：`web/js/store.js#L16-L19`、`web/js/store.js#L98-L102`、`web/js/app.js#L99-L106`
- **根因**：`isEntry(e)` 仅校验 `title`/`grade`/`attempts`/`best` 以及 `wrong.picked`/`wrong.count`，未校验 `e.passed`（应为 boolean）、`e.wrong.date`（应为 string）和 `e.wrong.fixed`（应为 boolean）。若存档字段缺失或类型错误：
  1. `app.js` 渲染 `${e.date} 选择了：${e.picked}` 时出现 `"undefined 选择了：..."`；
  2. `wrongbook()` 中 `a.fixed - b.fixed` 计算出 `NaN`，破坏排序。
- **最小复现**：在浏览器 DevTools 控制台执行：
  ```js
  localStorage.setItem("debuger.progress.v1", JSON.stringify({
    cases: { "case-01": { title: "测试", grade: "C", attempts: 1, best: 40, wrong: { picked: "误判", count: 1 } } },
    muted: false
  }));
  location.reload();
  ```
  实际：错题本显示 `undefined 选择了：误判`，`fixed` 为 `undefined`。
- **修复方向**：在 `isEntry(e)` 中补充 `typeof e.passed === "boolean"`（或缺省归一）以及 `wrong !== null` 时校验 `typeof e.wrong.date === "string"` 与 `typeof e.wrong.fixed === "boolean"`；在 `wrongbook()` 中显式用 `Number(Boolean(a.fixed)) - Number(Boolean(b.fixed))`。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`
- **CC 结论**：成立。缺字段或类型错误的条目现在按损坏条目忽略，`passed`、`causeOk` 一并校验。

### DBG-P1-02：JS 与 Python 在 `limit_min` / `limit` 上的真值判断语义不一致
- **级别**：P1 | **状态**：不成立
- **地址**：`web/js/schema.js#L90`、`tools/case_rules.py#L130`、`web/js/app.js#L245`、`web/js/app.js#L510`
- **根因**：Python `case_rules.py` 使用 `"limit_min" in when` / `"limit" in item`，而 JS `schema.js` 使用 `when.limit_min && ...`、`app.js` 使用 `if (a.limit)` / `e.limit ? ...`。当数值为 `0` 时，JS 误将其当作“未设置”。
- **最小复现**：构造含 `when: { instrument: "psu", limit_min: 0 }` 或 `limit: 0` 的病例对象，分别调用 `case_rules.hazard_matches()` 与 `DebugER.Rules.firstHazard()` / `evidenceName()` 比对行为。
- **修复方向**：JS 端统一改用 `has(when, "limit_min")`、`has(a, "limit")`、`has(e, "limit")`（或 `!== undefined`），并在 `tests/test_cases.py` 补充 `0` 值一致性用例。
- **跟踪**：`[x] CC复现：不成立` / `[x] 无需修复` / `[x] 已加测试锁定`
- **CC 结论**：不成立。`schema.json` 对 `limit_min`、`limit`、`amps` 都要求 `gt: 0`，Python 与网页两端都拒绝 `0`，引擎收不到这个值。已加三个 `0` 值用例，两端报错一致。

### DBG-P1-03：`yaml.js` 行内结构解析在畸形引号/括号下存在死循环风险
- **级别**：P1 | **状态**：已修复
- **地址**：`web/js/yaml.js#L244-L254`、`web/js/yaml.js#L298`
- **根因**：
  1. `flowClosed()` 仅在 `QUOTE_LEAD.includes(text[i - 1])`（`" [{,:"`）时才进入引号扫描，若字符前紧邻普通字母（如 `x"y]z"`），引号状态判定失真，导致提前返回 `true` 并把残缺内容交给 `flowValue()`；
  2. `flowScalar()` 的循环条件为 `while (!",[]{}".includes(text[i]) && !(text[i] === ":" && " ,]}".includes(text[i + 1]))) i++;`，缺少 `i < text.length` 边界检查。当 `i >= text.length` 时 `text[i]` 为 `undefined`，`",[]{}".includes(undefined)` 返回 `false`，形成无限循环卡死标签页。
- **最小复现**：导入含 `a: [x"y]z"]` 或未闭合行内结构的 YAML 文本并调用 `DebugER.Yaml.parse(text)`。
- **修复方向**：`flowScalar()` 循环条件加入 `i < text.length &&`，并在 `flowClosed()` 中统一追踪非转义引号或拒绝裸标量中的畸形引号；同步检查 `tools/miniyaml.py` 保持一致并添加单测。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`
- **CC 结论**：成立，但上面的样例只会正常报错。真正的触发输入是 `a: [a ', [b' ],`：网页死循环，Python 抛 `IndexError`；`a: [a ', [' ],` 使 Python 抛 `RecursionError`。两端已补边界检查，并限制嵌套 50 层。

### DBG-P1-04：`tone()` 未处理 `AudioContext` 挂起与异常
- **级别**：P1 | **状态**：已修复
- **地址**：`web/js/app.js#L35-L46`
- **根因**：直接调用 `new AudioContext()` 与 `osc.start()`，既未在 `audio.state === "suspended"` 时调用 `audio.resume().catch(() => {})`，也未包裹 `try/catch`。部分浏览器限制或无音频设备环境下抛异常可能中断 `takeMeasurement()` 或 `showHazard()`。
- **最小复现**：在无音频设备/禁止自动播放策略的浏览器中触发通断蜂鸣或危险报警（或在 DevTools 将 `window.AudioContext` stub 为抛出 `NotAllowedError` 的构造函数）。
- **修复方向**：将 `tone()` 内部包裹 `try/catch`，当 `audio.state === "suspended"` 时安全调用 `audio.resume().catch(() => {})`，确保音效失败绝不影响测量与弹窗流程。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`
- **CC 结论**：成立。音频抛错时步数已扣，界面却不显示读数。

### DBG-P1-05：病例导入缺少文件大小限制及保留属性名回归测试
- **级别**：P1 | **状态**：已修复
- **地址**：`web/js/app.js#L117-L148`
- **根因**：`importCase()` 对拖入/选择的 `.yaml`/`.json` 文件直接 `await file.text()` 并同步送入 `Yaml.parse()`，未限制文件大小（如 2 MB），误拖入大文件将冻结页面主线程。此外需验证以 JS 原型链属性名（`constructor`、`toString`、`__proto__`）作为 case ID 或节点/选项 ID 时的校验与 `Store.get()` 行为。
- **最小复现**：拖入一个 >20 MB 的文本文件重命名为 `.yaml`；另构造 `id: constructor` 的病例 YAML 导入测试。
- **修复方向**：在 `load()` 中限制单文件大小（如 `<= 2 * 1024 * 1024` 字节）并提示友好错误；为 `constructor` / `toString` / `__proto__` 添加 YAML 解析与校验回归测试（`store.js` 和 `engine.js` 已使用 `Object.hasOwn` / `Map`，确认 `schema.js` 与 `app.js` 无遗漏）。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`
- **CC 结论**：冻结成立，但 2 MB 上限不够：未闭合的 `[` 使解析耗时按平方增长，256 KB 就冻结约 24 秒。已改为线性扫描，并设 512 KB 上限。保留字 ID 能正常导入和游玩，顺带修复 `jitter` 对这类节点名误取继承属性的问题。

### DBG-P2-01：根 README 测试数量未同步
- **级别**：P2 | **状态**：待用户决定
- **地址**：`README.md`、`../README.md#L13`
- **根因**：根 `README.md` 仍记录 `67 项测试通过`，当前实跑为 `90 passed`。
- **复现**：对照 `../README.md#L13` 与 `uv run pytest -q` 输出。
- **修复方向**：在所有修复完成后统一更新根 `README.md` 与子项目 `README.md` 中的测试数与状态描述。
- **跟踪**：`[x] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
- **CC 结论**：成立，但只涉及根 `README.md`，不在本次“只改 DebugER”的范围内，未改。DebugER 当前为 122 项；子项目 README 没有写测试数。

### DBG-P2-02：`edgeTimes()` 硬上限 2000 截断高频宽窗波形扫描
- **级别**：P2 | **状态**：已修复
- **地址**：`web/js/waves.js#L238-L246`
- **根因**：`edgeTimes(m, t0, t1, limit = 2000)` 在高频信号（例如数百 kHz PWM）跨多毫秒窗口时提前触发 `out.length < limit` 退出，导致窗口后半段的边沿峰值采样与 `biggestEdge()` 查找不完整。
- **最小复现**：调用 `DebugER.Waves.biggestEdge({ type: "pwm", freq: 500e3, duty: 0.5, low: 0, high: 12 }, 10e-3)`（约 10,000 个沿），仅检查前 2,000 个沿。
- **修复方向**：对 `biggestEdge()` 仅扫描单周期（周期信号）或提示采样上限；对 `capture()` 在沿数超过上限时均匀降采样而非只保留左侧前缀。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`
- **CC 结论**：一半成立。`capture()` 在第 2000 个沿之后丢失振铃尖峰，已修复；`biggestEdge()` 各周期相同，原结果正确。内置病例均未达到上限，不受影响。

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；纯离线原生 HTML/CSS/经典 JS + Canvas/SVG，**零外部 CDN**、零构建工具。Python 测试依赖仅在开发期使用。
- **版权与隐私**：
  - 全部 6 个内置病例均为原创教学模拟合成数据（页面顶部已显式标注“教学模拟病例 · 合成数据，非硬件实测”）。
  - 已追踪文件未发现个人姓名、邮箱、电话、令牌或私人路径。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。
  - **注意**：本地 `.pytest_tmp/` 含测试浏览器配置缓存（含扩展内第三方邮箱），已由 `.gitignore` 覆盖，严禁 `git add -f`。

## 5. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**122 passed in 10.29s**（`EXIT=0`）。Round 1 共 19/21 `[x]`，仅剩 `DBG-P2-01`（根 `../README.md#L13` 测试数 `67` → `122`）未同步。
- **源码复核**：已复核 `yaml.js`、`miniyaml.py`、`store.js`、`waves.js`、`app.js`，**无新增 P0/P1**。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `DBG-R2-P2-01` | P2 | 待CC评估 | `web/js/app.js#L126-L141` | 异步读取拖入文件期间若用户已点进病例，读完后 `showHome()` 会强制切回首页 |

### DBG-R2-P2-01：拖入文件异步读取完成后的界面跳转竞态
- **级别**：P2 | **状态**：待CC评估
- **地址**：`web/js/app.js#L126-L141`
- **根因**：`load()` 使用 `await file.text()` 异步读取多个文件，若读取期间用户已点击进入某病例（`play !== null`），完成后无条件调用 `showHome()` 与 `document.getElementById("import").scrollIntoView()` 会中断正在进行的推理会话。
- **修复方向**：在 `showHome()` 前检查是否仍在病例架视图（`play === null`），或改为右上角非侵入式状态提示。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
