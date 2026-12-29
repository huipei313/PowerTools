# VirtualPlant 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试（未修改任何源码或测试）
> 目标：供 CC 核对已修 P0 项并逐条复现修复剩余项。

## 1. 当前工作区快照

- **Git 差异**：26 个已修改文件（`+391 / -77`），另有新增未跟踪文件 `src/virtualplant/records.py`、`src/virtualplant/protocols/recorder.py`、`web/js/records.js`、`tests/test_records.py`、`tests/test_regressions.py`。
- **实跑验证**：`uv run pytest -q --tb=short`：**168 passed in 76.45s**（`EXIT=0`）。
- **上一轮 5 项 P0 修复核验（已落实到磁盘）**：
  1. DNS 重绑定与跨站 WS：`src/virtualplant/protocols/web.py#L36-L45,L87-L95,L182-L190`（`host_allowed()` + `Origin` 检查 + CSP）。
  2. SCPI 主控会话心跳隔离与行长上限：`src/virtualplant/protocols/scpi.py#L197-L209,L380,L410-L413`（`controls(session)` + `MAX_LINE = 4096`）。
  3. 路径穿越防护：`src/virtualplant/hub.py#L64-L68`（预设仅查目录内 stem）、`src/virtualplant/records.py#L112-L116`（存档 ID 正则 `[0-9-]{1,40}`）。
  4. 数值发散与回调异常隔离：`src/virtualplant/engine/simulator.py#L186-L188,L247-L252`、`src/virtualplant/hub.py#L172-L179`。
  5. 关断取消自动重试：`src/virtualplant/engine/simulator.py#L129-L132`（`self.trip["retry_at"] = None`）。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `VP-P0-01~05` | P0 | 已核实修复 | 见第 1 节 | DNS 重绑定/CSWSH、SCPI 会话心跳/缓冲、路径穿越、发散/回调隔离、关断取消重试 |
| `VP-P1-01` | P1 | 待CC复现修理 | `src/virtualplant/protocols/web.py#L110-L120`, `src/virtualplant/records.py#L150-L169` | RPC 处理在 asyncio 主事件循环同步执行，大 CSV 读取/扫描会阻塞实时仿真与 SCPI 看门狗 |
| `VP-P1-02` | P1 | 待CC复现修理 | `src/virtualplant/records.py#L101-L115,L150-L169` | `save()` 非原子写 CSV 且失败留孤儿文件；CSV 表头未防公式注入；`wave(..., points < 0)` 未拦截 |
| `VP-P1-03` | P1 | 待CC复现修理 | `src/virtualplant/protocols/web.py#L36-L45,L92` | `host_allowed()` 对 `extra` 域名及 WS `Origin` netloc 比较均区分大小写 |
| `VP-P1-04` | P1 | 待CC复现修理 | `src/virtualplant/plugins.py#L59-L88` | `resolve()` 会动态加载执行 YAML 指向的任意 `.py` 文件，需在文档明确受信任配置边界 |
| `VP-P1-05` | P1 | 待CC复现修理 | `src/virtualplant/protocols/scpi.py#L397-L423` | `ScpiServer.stop()` 与 `_serve()` 关闭连接未 `await wait_closed()`，关闭时可能遗留任务告警 |
| `VP-P2-01` | P2 | 待CC复现修理 | `README.md`, `../README.md#L9` | 根 README 仍写 `124 项测试通过`（实跑 `168 passed`）且未提及新增 `Recorder` 调参存档 |
| `VP-P2-02` | P2 | 待CC复现修理 | `src/virtualplant/plants/four_switch.py#L41-L45` | 需核查 `enable == 0` 且电感存在负向/反向电流时的 `decay_to_zero()` 物理语义 |

## 3. 剩余问题详情（供 CC 逐条复现修理）

### VP-P1-01：同步阻塞型 `record.*` RPC 可能拖慢实时仿真与 SCPI 看门狗
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/virtualplant/protocols/web.py#L110-L120`、`src/virtualplant/records.py#L126-L135,L150-L169`
- **根因**：WebSocket 消息处理直接同步调用 `self.rpc.handle(message, session)`。当调用 `record.wave`（最多解析 20,000 行 CSV）或 `record.list`（逐个解析全部 JSON 存档）时，会直接在 asyncio 主线程做磁盘 I/O 与解析，阻塞 `hub.run()` 与 SCPI `poll_watchdog()`。
- **最小复现**：积攒几十条大波形存档（每条 20,000 行）后并发请求 `record.list` / `record.wave`，观察 `hub.lagging` 升高及 SCPI 心跳抖动。
- **修复方向**：将 `record.wave` / `record.list` 等磁盘重操作通过 `asyncio.to_thread` 卸载到线程池执行（确保不与仿真状态共享可变对象）；或限制并发/缓存摘要索引。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-P1-02：`RecordStore` 原子性、CSV 公式注入与 `points < 0` 边界
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/virtualplant/records.py#L96-L115`、`src/virtualplant/records.py#L150-L169`
- **根因**：
  1. `save()` 直接写 `<rid>.csv`，若紧随其后的 `_write(meta)` 失败，磁盘会残留孤儿 `.csv` 文件；
  2. CSV 首行 `[f"# {NOTICE}", meta["title"], meta["trigger"]["detail"]]` 若 `title` 或 `detail` 以 `=`/`+`/`-`/`@` 开头（例如自定义故障/参数名或手动备注），Excel 打开时会触发公式解释；
  3. `wave(rid, signal, points=...)` 中 `size = -(-len(data) // points)` 当 `points < 0` 时计算出负数，`range(0, len(data), size)` 抛 `ValueError` 或返回空结果。
- **最小复现**：(a) 模拟 `_write(meta)` 抛 `OSError`，检查目录遗留 `.csv`；(b) 调用 `store.wave(rid, sig, points=-10)`。
- **修复方向**：(a) `save()` 的 `except` 块清理临时/新写 `.csv`；(b) 对写入 CSV 的文本单元格前置 `'` 中和 `=+-@\t\r`（保持数值列为纯数值）；(c) 校验 `points >= 0`（负数抛 `ParamRangeError`/`ParamValueError`）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-P1-03：`host_allowed()` 与 WebSocket `Origin` 校验区分大小写
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/virtualplant/protocols/web.py#L36-L45`、`src/virtualplant/protocols/web.py#L92`
- **根因**：
  1. `host_allowed()` 中 `name in extra` 未统一小写化（`extra` 中若配了 `"Bench.Example"` 则与 `urlsplit(...).hostname` 小写结果不匹配）；
  2. 第 92 行 `urlsplit(origin).netloc != host` 区分大小写（RFC 3986 规定主机名大小写不敏感，如 `Origin: http://LOCALHOST:8765` 与 `Host: localhost:8765` 会被误拒）。
- **最小复现**：向 WebSocket 发送 `Host: localhost:8765` 与 `Origin: http://LOCALHOST:8765`，实际返回 `403`。
- **修复方向**：`extra_lower = {h.lower().rstrip(".") for h in extra}`；`Origin` 校验比较 `(urlsplit(origin).netloc).lower() != host.lower()`（同时忽略默认端口差异如需要）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-P1-04：插件加载 `resolve()` 执行任意本地 `.py` 文件的信任边界
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/virtualplant/plugins.py#L59-L88`
- **根因**：`resolve()` 支持从预设/服务 YAML 中指定任意 `相对路径.py:属性` 并用 `importlib` 执行。虽是通用插件框架的预期能力，但如果用户运行来源不明的第三方预设包，即等于执行任意代码。
- **修复方向**：在 `README.md` 与 `docs/CONFIG.md` 明确标注安全边界（“YAML 预设可加载任意 `.py` 插件与 C 动态库，仅运行可信配置”），无需破坏插件能力。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-P1-05：SCPI 服务端关闭未 `await wait_closed()`
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/virtualplant/protocols/scpi.py#L397-L423`
- **根因**：`stop()` 调用 `self.server.close()` 和 `writer.close()` 后立即返回，`_serve()` 的 `finally` 也未 `await writer.wait_closed()`，在快速启停或测试退出时可能触发未等待协程或端口短暂占用。
- **修复方向**：在 `stop()` 中 `await self.server.wait_closed()`（取消 watchdog 后捕捉 `CancelledError`），并在 `writer.close()` 后用 `contextlib.suppress(OSError)` 包裹 `await writer.wait_closed()`。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-P2-01：根 README 测试数与新增 `Recorder` 文档滞后
- **级别**：P2 | **状态**：待CC复现修理
- **地址**：`README.md`、`../README.md#L9`
- **根因**：根 README 仍写 `124 项测试通过`，当前实跑 `168 passed`；且未列出新增的调参存档（`Recorder` / `records.py` / `web/js/records.js`）。
- **修复方向**：修理完成后更新根 README 与子项目 README。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-P2-02：四开关模型关断瞬间的 `decay_to_zero()` 反向电流语义核查
- **级别**：P2 | **状态**：待CC复现修理
- **地址**：`src/virtualplant/plants/four_switch.py#L41-L45`
- **根因**：`inputs["enable"] == 0` 时直接调用 `decay_to_zero(self.il, dt, vout + 2 * DIODE_DROP, dcr, l)`。请 CC 核对 `base.py` 中 `decay_to_zero` 在 `self.il < 0`（如同步整流空载反向电感电流）时是否正确按体二极管反向路径衰减回 0 而不是截断跳变。
- **修复方向**：如已正确处理则在测试中补一条负电感电流关断回归断言；如直接钳零则补充说明或对称衰减公式。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；纯原生离线前端，**零外部 CDN**；Python 依赖精简（`websockets`、PyYAML）。
- **版权与隐私**：
  - 界面、描述与存档均明确标注 `虚拟仿真数据，非硬件实测`。
  - 已追踪文件未发现个人姓名、邮箱、电话、真实 Tailscale 域名或令牌。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。

## 5. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**198 passed in 53.09s**（`EXIT=0`；新增 `src/virtualplant/export.py`、`examples/scripts/load_regulation.py`、`tests/test_lab.py`）。
- **Round 1 核验（CC 已修改部分代码但尚未勾选本文件第 3 节复选框）**：
  - `VP-P1-03`（`host_allowed()` 与 WS `Origin` 大小写）：**已修复**（`src/virtualplant/protocols/web.py#L38,L94`）。
  - `VP-P1-04`（插件 `.py`/C 信任边界文档）：**已修复**（`README.md#L45`、`docs/CONFIG.md#L52,L54`）。
  - `VP-P1-01`（同步 RPC 阻塞）：**部分缓解**（`RecordStore.list()` 已加 mtime 缓存，`web.py#L114` 仍同步执行 `record.wave()` 读大 CSV）。
  - `VP-P1-02`（`RecordStore`）：**部分修复**（`save()` 失败清理孤儿 `.csv` 已修；但 `records.py#L104` CSV 首行 `title`/`detail` 仍未防公式注入，且 `records.py#L167` `wave(..., points=-10)` 仍绕过抽样返回全量数据——**均已实测复现**，输出 `# 虚拟仿真数据，非硬件实测,"=SUM(1,1)",+cmd` 与 `len=100`）。
  - `VP-P1-05`（`ScpiServer.stop()` 未 `wait_closed()`）：**仍未修复**（已并入下表 `VP-R2-P1-03`）。
  - `VP-P2-01`（根 `../README.md#L9` 测试数 `124` → `198`）：**仍待更新**。
  - `VP-P2-02`（`decay_to_zero()` 负电流语义）：已核实 `src/virtualplant/plants/base.py#L51-L57` 对称衰减过零截止逻辑正常（关断反向电动势用 `vout` 近似属可接受简化）。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `VP-R2-P1-01` | P1 | 待CC复现修理 | `web/js/app.js#L218,L229,L231` | 首包 `system.describe` 返回前点击 `#output` / `#sim-pause` / `#csv` 抛出 `TypeError`（`state`/`current` 为 `null`） |
| `VP-R2-P1-02` | P1 | 待CC复现修理 | `web/js/records.js#L130-L143` | `drawOverlay()` 未防 `t1 === t0`，`(t - t0) / (t1 - t0)` 产生 `NaN` |
| `VP-R2-P1-03` | P1 | 待CC复现修理 | `src/virtualplant/protocols/vofa.py#L70-L78`, `src/virtualplant/protocols/scpi.py#L397-L423` | `VofaStream.stop()` 与 `ScpiServer.stop()`（合并 `VP-P1-05`）均未 `await self.server.wait_closed()` 及 `await writer.wait_closed()` |
| `VP-R2-P2-01` | P2 | 待CC评估 | `src/virtualplant/export.py#L36` | `ts = 1 / value_of(c.sync)` 缺 `sync <= 0` 防御性校验 |

### VP-R2-P1-01：初始化前点击控制台按钮触发 `TypeError`
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/app.js#L218,L229,L231`
- **根因**：页面加载后、WebSocket 首包 `system.describe` 返回之前，`state` 与 `current` 仍为 `null`，此时点击 `#output`、`#sim-pause` 或 `#csv` 会直接解引用触发未捕获 `TypeError`。
- **修复方向**：在按钮回调开头加空值守卫（`if (!state) return;`），或初始将相关按钮置为 `disabled` 直至 `system.describe` 完成。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-R2-P1-02：`drawOverlay()` 未防时间跨度 `t1 === t0`
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`web/js/records.js#L130-L143`
- **根因**：`drawOverlay()` 计算 `(t - t0) / (t1 - t0)` 与 `ticks(t0, t1, ...)` 时未保护 `t1 === t0`，单点或退化窗口会导致 `NaN` 坐标污染 Canvas。
- **修复方向**：当 `!(t1 > t0)` 时提前返回空状态提示或兜底非零跨度。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-R2-P1-03：`VofaStream.stop()` 与 `ScpiServer.stop()` 未等待关闭完成
- **级别**：P1 | **状态**：待CC复现修理（合并原 `VP-P1-05`）
- **地址**：`src/virtualplant/protocols/vofa.py#L70-L78`、`src/virtualplant/protocols/scpi.py#L397-L423`
- **根因**：两处 `stop()` 调用 `close()` 后均未 `await self.server.wait_closed()` 和 `await writer.wait_closed()`，快速启停或测试退出时可能残留未等待协程或端口短暂占用。
- **修复方向**：取消后台任务后捕捉 `CancelledError`，并 `await server.wait_closed()` 及 `contextlib.suppress(OSError)` 包裹的 `await writer.wait_closed()`。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### VP-R2-P2-01：`export.py` 采样周期计算缺零值防御
- **级别**：P2 | **状态**：待CC评估
- **地址**：`src/virtualplant/export.py#L36`
- **根因**：`ts = 1 / value_of(c.sync)` 假定预设已约束 `sync > 0`，缺乏防御性校验。
- **修复方向**：在计算前校验 `sync > 0`，不满足时给出明确错误或跳过该字段换算。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
