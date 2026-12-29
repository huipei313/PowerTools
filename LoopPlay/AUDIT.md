# LoopPlay 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试（未修改任何源码或测试）
> 目标：供 CC 核对已修项并逐条复现修复剩余项。

## 1. 当前工作区快照

- **Git 差异**：18 个已修改文件（`+346 / -63`），无额外未跟踪源码文件。
- **实跑验证**：`uv run pytest -q --tb=short`：**28 passed, 125 subtests passed in 50.19s**（`EXIT=0`）。
- **上一轮修复核验（已落实到磁盘）**：
  - `D >= 1` 非物理解：`web/js/engine/topologies.js#L36-L42` 已通过 `if (!(q > 0))` 与 `if (!(D > 0))` 拦截。
  - 音频 `NaN`/越界参数：`web/js/engine/audio.js#L11-L13,L76,L99,L137,L196` 已引入 `within(...)` 开区间校验。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `LP-P0-01` | P0 | 已核实修复 | `web/js/engine/topologies.js#L36-L42` | 寄生电阻过大导致 `D >= 1` 非物理解（已加 `q > 0` / `D > 0` 保护） |
| `LP-P0-02` | P0 | 已核实修复 | `web/js/engine/audio.js#L11-L13,L76,L99,L137,L196` | 音频核心参数越界产生 `NaN`/失控计算（已加 `within()`，但 sweep 分支仍漏检见 `LP-P1-01`） |
| `LP-P1-01` | P1 | 待CC复现修理 | `web/js/engine/audio.js#L98-L116` | `burstTone()` 在 `sweep === true` 时未校验 `fStart`/`fStop`/`sr`/`seconds`，`fStart <= 0` 会致 `K = Infinity` 卡死 |
| `LP-P1-02` | P1 | 待CC复现修理 | `web/js/engine/audio.js#L148-L150,L178-L183` | `pcm.system()` 未拦截 `det === 0`；`pcm.bifurcation()` 在 `columns <= 1` 时除零得 `D = NaN` |
| `LP-P1-03` | P1 | 待CC复现修理 | `web/js/engine/topologies.js#L129,L140` | LLC `ro` 公式缺分母 `Vo - dVdR * R === 0` 保护；未知 `p.bridge` 值静默退化为半桥 `0.5` |
| `LP-P1-04` | P1 | 待CC复现修理 | `web/js/engine/loop.js#L392-L399` | 自定义对象在直流点同时含零点与极点（`s=0` 或 `z=1`）时 `steadyState()` 算出 `0/0 = NaN` |
| `LP-P1-05` | P1 | 待CC复现修理 | `web/js/engine/challenge.js#L113-L120` | `restoreStats()` 向普通对象 `{}` 直接写入来自 `localStorage` 的键 `s.levels[id]`（原型键风险） |
| `LP-P2-01` | P2 | 待CC复现修理 | `README.md`, `../README.md#L12` | 根 README 测试数 `36 + 20` 与当前 pytest（`28 passed, 125 subtests passed`）表述不一致 |
| `LP-P2-02` | P2 | 待CC复现修理 | `web/js/engine/loop.js#L353` | `stepDigital()` 将 `cycles` 硬截断到 `6000` 但未在 `warnings` 中提示窗口被截短 |

## 3. 剩余问题详情（供 CC 逐条复现修理）

### LP-P1-01：`burstTone()` 扫频模式漏检 `fStart`/`fStop`/`sr`/`seconds`
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/engine/audio.js#L98-L116`
- **根因**：`within('fBurst', o.fBurst, 0, o.sr / 2)` 仅在 `if (!o.sweep)` 分支执行；当 `o.sweep === true` 时，`o.fStart`、`o.fStop`、`o.sr`、`o.seconds` 均未校验，第 106 行 `K = Math.floor(NYQ * o.sr / o.fStart)` 在 `fStart <= 0` 时得到 `Infinity` 或负数，导致 `fourierPWL` 死循环或内存耗尽；`fStop <= 0` 则使 `Math.log(o.fStop / o.fStart)` 为 `NaN`/`-Infinity`。
- **最小复现**：调用 `LP.audio.burstTone({ sweep: true, fStart: 0, fStop: 5000, sr: 48000, seconds: 1, duty: 0.5, fRes: 2000, Q: 5, mix: 0.5 })`。
- **修复方向**：在 `burstTone()` 入口校验 `sr > 0`、`seconds > 0`；在 `else`（sweep）分支补充 `within('fStart', o.fStart, 0, o.sr / 2)` 和 `within('fStop', o.fStop, 0, o.sr / 2)`，并建议同步限制 `K` 上限（如 `Math.min(MAX_HARM, ...)`）。同时检查 `inductorTone()`、`pcmTone()` 对 `seconds` 与 `sr` 的校验。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-P1-02：`pcm.system()` 缺失奇异矩阵保护 & `pcm.bifurcation()` 除零
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/engine/audio.js#L148-L150`、`web/js/engine/audio.js#L178-L183`
- **根因**：
  1. `pcm.system()` 计算 `fixed = [(b[0]*a22 - a12*b[1])/det, ...]` 前未检查 `Math.abs(det) < 1e-12` 或结果有限性；
  2. `pcm.bifurcation()` 计算 `D = d0 + (d1 - d0) * c / (columns - 1)`，当 `columns === 1` 时 `0 / 0 = NaN`（当 `columns < 1` 无防护）。
- **最小复现**：调用 `LP.audio.pcm.bifurcation(0.5, 0.2, 0.8, 1, 8)` -> 抛出 `within('D', NaN, ...)` 错误或返回含 `NaN` 坐标。
- **修复方向**：在 `pcm.system()` 中断言 `Math.abs(det) > 1e-12` 且 `fixed` 有限；在 `pcm.bifurcation()` 中要求 `columns >= 2` 或对 `columns === 1` 直接取 `d0`。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-P1-03：LLC 建模 `ro` 分母可能为零 & `p.bridge` 无合法性校验
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/engine/topologies.js#L129`、`web/js/engine/topologies.js#L140`
- **根因**：
  1. 第 140 行 `const ro = Math.max(0, dVdR * R * R / (Vo - dVdR * R));`，当 `Vo - dVdR * R === 0`（或接近 `0`）时产生 `Infinity`/`NaN`，污染状态矩阵 `A`；
  2. 第 129 行 `const kb = p.bridge === 'full' ? 1 : 0.5;`，若配置拼错（如 `'Full'` 或 `'half_bridge'`），静默按半桥计算。
- **最小复现**：传入 `bridge: 'Full'` 调用 `LP.topologies.build('llc', params)`，实际未报错且 `kb = 0.5`；构造 `Vo === dVdR * R` 工况时 `ro` 为 `Infinity`/`NaN`。
- **修复方向**：校验 `p.bridge` 仅允许 `undefined | 'half' | 'full'`；计算 `ro` 时检查分母 `den = Vo - dVdR * R`，当 `den <= 1e-12 * Vo` 时限制为大有限值或抛出清晰物理不可行错误。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-P1-04：自定义对象直流零极点相消时 `steadyState()` 输出 `NaN`
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/engine/loop.js#L392-L399`
- **根因**：当 `sys.custom` 的传递函数在直流点（连续 `s=0` 或离散 `z=1`）同时存在零点和极点时，`L0` 累乘 `0` 后再除以 `0`，`0 / 0` 得到 `NaN`，且后续 `1 / (1 + sign * L0)` 传播为 `NaN`。
- **最小复现**：配置 custom 对象 `G(s) = s / (s * (s + 1))`（或离散 `(z-1)/((z-1)*(z-0.5))`）运行 `LP.loop.analyze(cfg)`，检查 `res.step.final`。
- **修复方向**：在计算 `L0` 前先对直流点附近的零极点成对抵消，或统计净阶次差 `dcOrder = zCount - pCount`（`dcOrder > 0` 得 `0`，`dcOrder < 0` 得 `∞` 继而稳态误差为 `0`）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-P1-05：`restoreStats()` 向普通对象写入未过滤的 `localStorage` 键
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/engine/challenge.js#L113-L120`
- **根因**：`s.levels` 为普通字面量 `{}`，遍历 `Object.entries(src.levels || {})` 时未过滤 `__proto__`、`constructor`、`prototype`，存在原型键污染隐患。
- **最小复现**：传入 `JSON.parse('{"levels":{"__proto__":{"played":99,"wins":99}}}')` 给 `LP.challenge.restoreStats()`。
- **修复方向**：过滤保留键（`if (id === '__proto__' || id === 'constructor' || id === 'prototype') continue;`）或将 `levels` 初始化为 `Object.create(null)`（注意序列化兼容性）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-P2-01：根 README 测试数与当前实跑结果表述不一致
- **级别**：P2 | **状态**：待CC复现修理
- **地址**：`README.md`、`../README.md#L12`
- **根因**：根 README 写 `36 项测试 + 20 项 Python 数值校验通过`，当前 `uv run pytest -q` 报告 `28 passed, 125 subtests passed`。
- **修复方向**：修理完成后统一校准根 README 与子项目 README 中的统计口径。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-P2-02：`stepDigital()` 截断 `cycles` 到 `6000` 时缺少提示
- **级别**：P2 | **状态**：待CC复现修理
- **地址**：`web/js/engine/loop.js#L353`
- **根因**：`Math.min(6000, Math.max(10, Math.ceil(tEnd / sys.Ts)))` 在高采样率或大 `timeScale` 下静默截短仿真时间窗口，用户可能误判尚未稳定。
- **修复方向**：当 `Math.ceil(tEnd / sys.Ts) > 6000` 时向 `sys.warnings` 追加一条说明（例如“数字阶跃仿真已截断为前 6000 个采样周期”）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；纯原生离线 HTML/CSS/JS + Canvas/Web Audio API，**零外部 CDN**、零构建依赖。
- **版权与隐私**：
  - 全部模型与音频合成均为原创解析计算，无第三方商业库或真实个人数据。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。

## 5. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**36 passed, 137 subtests passed in 55.78s**（`EXIT=0`）。
- **Round 1 核验（CC 已修改部分代码但尚未勾选本文件第 3 节复选框）**：
  - `LP-P1-01`（`burstTone` sweep 参数校验，见 `web/js/engine/audio.js#L105-L106`）、`LP-P1-04`（直流零极点相消 `steadyState`，见 `web/js/engine/loop.js#L397-L403`）、`LP-P2-02`（`stepDigital` 6000 周期截断警告，见 `web/js/engine/loop.js#L465`）：**已修复**。
  - `LP-P1-02`：**部分修复**（`bifurcation` 已修，`audio.js#L155-L156` `pcm.system()` 仍缺 `Math.abs(det) < 1e-12` 保护）。
  - `LP-P1-03`：**部分修复**（LLC `ro` 已改 `sens` 钳位，`topologies.js#L126` 未知 `p.bridge` 仍静默按 `'half'` 处理）。
  - `LP-P1-05`：**部分修复**（`challenge.js#L118-L120` 已滤 `__proto__`，未滤 `constructor` / `prototype`）。
  - `LP-P2-01`（根 `../README.md#L12` 测试数）：**仍待更新**（应校准为 `36 passed, 137 subtests`）。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `LP-R2-P1-01` | P1 | 待CC复现修理 | `web/js/ui/audio-view.js#L35-L68,L106` | `ensureContext()` 缺 `try/catch`、`resume()` 缺 `.catch()`、`render()` 缺异常保护致播放状态残留；`draw()` 第 106 行硬编码 `seq[15].valley` |
| `LP-R2-P2-01` | P2 | 待CC评估 | `web/js/engine/challenge.js#L99` | `fc === null` 时 `fc / Math.min(...a.rhpz)` 被隐式算出 `0` 而非 `null` |

### LP-R2-P1-01：`audio-view.js` 音频上下文异常保护与硬编码索引
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/ui/audio-view.js#L35-L68,L106`
- **根因**：`ensureContext()` 未包裹 `try/catch`，`st.ctx.resume()` 返回的 Promise 未 `.catch(() => {})`，`render()` 在定时器内执行也无异常保护，一旦出错会导致音频 UI 停留在播放态且状态过期；此外 `draw()` 第 106 行直接访问 `seq[15].valley`，假定 `seq.length >= 16`。
- **修复方向**：为 `ensureContext()` / `render()` 增加 `try/catch` 与错误提示回退，为 `resume()` 补 `.catch(() => {})`；将 `seq[15]` 改为先检查 `seq.length` 或安全回退末元素。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### LP-R2-P2-01：`challenge.js` `fc === null` 时 `rhpzRatio` 计算为 `0`
- **级别**：P2 | **状态**：待CC评估
- **地址**：`web/js/engine/challenge.js#L99`
- **根因**：当 `fc === null` 时，JS 将 `null / Math.min(...a.rhpz)` 隐式转为 `0`，传给 `add('rhpz', ..., fc !== null && q <= g.rhpzRatio, q, ...)` 后界面显示数值 `0` 而非空/缺失状态。
- **修复方向**：改为 `const q = fc !== null ? fc / Math.min(...a.rhpz) : null;`。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
