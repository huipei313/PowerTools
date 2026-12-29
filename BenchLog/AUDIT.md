# BenchLog 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试 + 最小复现脚本验证（未修改任何源码或测试）
> 目标：供 CC 逐条复现、判断并修复后勾选跟踪。

## 1. 当前工作区快照

- **Git 差异**：17 个已修改文件（`+621 / -89`），无额外未跟踪源码文件。
- **实跑验证**：
  - `uv run pytest -q --tb=short`：**196 passed in 35.63s**（`EXIT=0`）。
  - 已用 `.venv\Scripts\python.exe` 实测复现 `BLG-P1-01`、`BLG-P1-02`。
- **上一轮状态**：BenchLog 待转 CC 修理。
- **CC 处理结果（2026-12-27）**：9 条均已判断并处理；修复后 `uv run pytest -q`：**221 passed**。下文的行号和“根因”描述的是修复前的代码。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `BLG-P0-01` | P0 | 已修复（实际风险低于 P0） | `src/benchlog/server.py#L36-L39,L216-L224,L331` | 同源托管 `/files/reports/...` 的 `.html`/`.svg` 且 CSP 允许 `'unsafe-inline'` 脚本，存在同源脚本执行风险 |
| `BLG-P1-01` | P1 | 已修复 | `src/benchlog/records.py#L259-L263` | `matches_plan_condition()` 未检查新增工况参数，计划修改后旧记录仍误判为匹配（**已实测复现**） |
| `BLG-P1-02` | P1 | 已修复 | `src/benchlog/charts.py#L84-L89` | 空 `Series.points` 且 `include_zero=False` 时 `render()` 抛 `ValueError`（**已实测复现**） |
| `BLG-P1-03` | P1 | 已修复 | `src/benchlog/records.py#L197,L219-L224,L232` | `_claim_stem()` `lock.unlink()` 缺 `missing_ok=True`；`save_record()` 非原子写 JSON；`load_records()` 越界访问无关 JSON |
| `BLG-P1-04` | P1 | 已修复 | `src/benchlog/server.py#L64-L66` | `parse_multipart()` 正则不支持 RFC 5987 `filename*=` 及转义引号 `\"` |
| `BLG-P1-05` | P1 | 已修复 | `web/app.js#L139-L143` | 实时预览中派生公式计算失败时仅显示 `—`，未展示 `error` 原因 |
| `BLG-P1-06` | P1 | 已修复 | `src/benchlog/server.py#L322-L324` | `_write()` 在返回 `401`/`403` 前仍读取最多 1 MiB 请求体，可能导致客户端超时挂起 |
| `BLG-P2-01` | P2 | 已修复（`pop` 部分不成立） | `src/benchlog/cli.py#L67-L95` | `cmd_import` 批量写入中途失败无回滚；`load_submissions` 就地 `item.pop("images", [])` |
| `BLG-P2-02` | P2 | 已修复 | `README.md`, `../README.md#L14` | 根 README 仍写 `144 项测试通过`（实跑 `196 passed`）；手机真机与 Tailscale 链路尚未实测 |

## 3. 问题详情（供 CC 逐条复现修理）

### BLG-P0-01：同源报告/SVG 与 `script-src 'unsafe-inline'` 的 CSP 过于宽松
- **级别**：P0 | **状态**：已修复（实际风险低于 P0）
- **地址**：`src/benchlog/server.py#L36-L39`、`src/benchlog/server.py#L216-L224`、`src/benchlog/server.py#L331`、`src/benchlog/report.py#L430`
- **根因**：`/files/` 与 `/api/records`、`/api/report` 处于同一源下，`_FILE_TYPES` 直接返回 `.html` 与 `.svg`，而全局 `_CSP` 为所有响应统一附加了 `script-src 'self' 'unsafe-inline'`。一旦归档或报告目录混入外部 `.svg`/`.html`（或未来模板某处转义遗漏），脚本可在同源上下文直接调用 `/api/records` 或 `/api/report`。
- **最小复现**：启动 `benchlog serve`，查看 `/`、`/files/reports/.../report.html`、`/files/reports/.../charts/*.svg` 的 `Content-Security-Policy` 响应头，均可看到 `script-src 'self' 'unsafe-inline'`。
- **修复方向**：按响应类型分级收紧 CSP（参考 `RadarFlow/src/radarflow/render/html.py`）：
  1. 录入页 `/` 已外置 `/app.js`，改为 `script-src 'self'`（移除 `'unsafe-inline'`）；
  2. `.svg` 响应使用 `default-src 'none'; style-src 'unsafe-inline'`（彻底禁止脚本）及 `Content-Disposition: inline`；
  3. 生成的 `report.html` 在 `<head>`/`_write` 中改用 `script-src 'sha256-...'` / `style-src 'sha256-...'` 哈希白名单，并禁用外部 `.html` 直读或施加严格沙箱 `sandbox allow-scripts`（不带 `allow-same-origin`）。
- **CC 判定**：部分成立。CSP 过宽属实，但没有找到可直接利用的路径：上传 SVG/HTML 返回 400，伪装成 PNG 的文件以 `image/png` + `nosniff` 返回。按纵深防御修复：录入页只允许 `'self'`，报告只允许自带脚本的哈希，图片、SVG、Markdown、JSON 禁止脚本。未给 `report.html` 加 `sandbox`：担心启用访问码时图片无法加载（未实测）。
- **回归测试**：`test_content_security_policy_per_file_type`、`test_report_allows_only_its_own_script`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P1-01：`matches_plan_condition()` 漏检测试计划新增的工况参数
- **级别**：P1 | **状态**：已修复
- **地址**：`src/benchlog/records.py#L259-L263`
- **根因**：当前实现为：
  ```python
  return current is not None and all(current.params.get(k) == v for k, v in record["condition"]["params"].items())
  ```
  仅遍历旧记录中已有的键，忽略了 `test_plan.yaml` 后来新增的工况参数（如温度 `temp: 85`）。
- **最小复现**（已在 `.venv` 实测）：
  - 新计划工况 `c1.params = {"vin": 24.0, "temp": 85.0}`
  - 旧记录 `record["condition"]["params"] = {"vin": 24.0}`
  - 实际输出：`matches_plan_condition(p, rec_old) -> True`（期望 `False`，避免跨温度混比基准）。
- **修复方向**：改为严格键集合相等且使用 `math.isclose` 容差比较：
  `current.params.keys() == old_params.keys() and all(math.isclose(current.params[k], old_params[k], rel_tol=1e-9, abs_tol=1e-12) for k in old_params)`。
- **CC 判定**：成立。新增、删除、修改工况参数都会使旧记录退出基准对比，并逐项提示。
- **回归测试**：`test_added_condition_param_stops_comparison`、`test_changed_condition_is_reported`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P1-02：`charts.render()` 在全部序列为空且 `include_zero=False` 时崩溃
- **级别**：P1 | **状态**：已修复
- **地址**：`src/benchlog/charts.py#L84-L89`
- **根因**：`series = [s for s in series if s.points]` 过滤后若为空且 `include_zero=False`，`values` 为空列表，随后的 `min(values)` 抛出 `ValueError`。
- **最小复现**（已在 `.venv` 实测）：
  ```python
  from benchlog.charts import render, Series
  render('T', 'S', 'V', ['C1'], [Series('a', 1, [])], include_zero=False)
  ```
  实际输出：`ValueError: min() iterable argument is empty`。
- **修复方向**：在 `values` 计算后若 `not values`，显式抛出领域异常或渲染空状态 SVG 占位文案（如“无有效数据点”），并补充单元测试。
- **CC 判定**：直接调用 `render()` 时成立；从 `build_charts` 的代码看，正常生成报告走不到这里。现在抛出带图表标题的明确错误。
- **回归测试**：`test_empty_chart_is_refused_with_its_title`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P1-03：归档文件锁清理、非原子写入与无关 JSON 误报
- **级别**：P1 | **状态**：已修复
- **地址**：`src/benchlog/records.py#L197`、`src/benchlog/records.py#L219-L224`、`src/benchlog/records.py#L232`
- **根因**：
  1. `_claim_stem()` 的 `finally: lock.unlink()` 未传 `missing_ok=True`，若锁文件被外部清理将掩盖真实异常；
  2. `save_record()` 直接以 `"x"` 模式写入 `<stem>.json`，若进程在写盘中途被中断会留下截断的半成品 JSON（对比之下，同仓库 `VirtualPlant` 已采用 `.tmp` + `os.replace`）；
  3. `load_records()` 在校验 `isinstance(record, dict)` 与 `project` 字段前直接索引 `record["project"]["id"]`，若 `archive/` 下存在其他工具生成的 JSON 会被笼统报为“未计入报告/损坏”。
- **最小复现**：(a) 在 `_claim_stem()` 内删除 `.lock` 后退出上下文，抛出 `FileNotFoundError`；(b) 在 `archive/` 放入 `{"foo": "bar"}` 并执行 `benchlog list`，产生损坏提示。
- **修复方向**：`lock.unlink(missing_ok=True)`；JSON 先写同目录临时文件、flush 后 `os.replace` 为 `<stem>.json`（保留图片失败回滚逻辑）；`load_records()` 先判断 `isinstance(record, dict) and isinstance(record.get("project"), dict)`。
- **CC 判定**：三点均成立。锁文件缺失不再报错；JSON 先写临时文件再改名；无关 JSON 提示“不是 BenchLog 记录，已忽略”。
- **回归测试**：`test_lock_removed_by_someone_else_does_not_fail_the_save`、`test_record_json_appears_only_when_complete`、`test_unrelated_json_is_ignored_not_called_damaged`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P1-04：`parse_multipart()` 不支持 RFC 5987 文件名编码与转义引号
- **级别**：P1 | **状态**：已修复
- **地址**：`src/benchlog/server.py#L64-L66`
- **根因**：正则 `re.findall(r'(\w+)="([^"]*)"', ...)` 无法解析带中文/非 ASCII 名称的 RFC 5987 语法（`filename*=UTF-8''%E7%A4%BA...`）或含 `\"` 转义引号的 `filename`。当移动浏览器仅发送 `filename*` 时，`params.get("filename")` 为 `None`，图片被当作未知表单项直接返回 `400`。
- **最小复现**：构造 `Content-Disposition: form-data; name="image"; filename*=UTF-8''%E6%B3%A2%E5%BD%A2.png` 调用 `parse_multipart()` 与 `submission_from_parts()`。
- **修复方向**：兼容解析 `filename*`（UTF-8 百分号解码）及 `\"` 转义引号；或改用标准库 `email.parser.BytesParser` 解析 multipart 头部。
- **CC 判定**：成立，会影响部分 HTTP 库。“移动浏览器仅发送 `filename*`”一说未见依据；直接以 UTF-8 发送的中文名原本就能解析。
- **回归测试**：`test_file_name_encodings`、`test_oversized_part_header_is_refused`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P1-05：实时预览吞掉了派生公式的报错信息
- **级别**：P1 | **状态**：已修复
- **地址**：`web/app.js#L139-L143`
- **根因**：后端 `/api/preview` 返回 `derived[key] = { value, unit, formula, error }`，但前端仅渲染 `format(result.derived[item.key].value)`，当公式出现“除数为 0”“定义域错误”等 `error` 时，界面仅静默显示 `—`。
- **最小复现**：在任意含 `Pout / Pin` 等公式的测试计划录入页输入 `Pin = 0`，查看效率预览项仅显示 `—`，看不到“除数为 0”。
- **修复方向**：当 `value === null && error` 时在 `<dd>` 显示 `—（${error}）` 或附带错误提示样式/title。
- **CC 判定**：成立。预览现在显示“未能计算：除数为 0”等原因。
- **回归测试**：`test_entry_page_explains_failed_formulas_and_keeps_session_fields`（无头浏览器；已确认换回旧写法时会失败）
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P1-06：未鉴权或跨站 `401`/`403` 响应仍先排空最多 1 MiB 请求体
- **级别**：P1 | **状态**：已修复
- **地址**：`src/benchlog/server.py#L322-L324`
- **根因**：`_write()` 在发送 `401`/`403` 之前执行 `if 0 < self._unread <= 1024 * 1024: self.rfile.read(self._unread)`。携带 `Expect: 100-continue` 或提前等待 401 挑战的客户端可能被服务器阻塞直至 60s `timeout`。
- **最小复现**：向启用 `BENCHLOG_ACCESS_CODE` 的服务发起无认证头但声明 `Content-Length: 500000` 且未立即发送 body 的 `POST /api/records`。
- **修复方向**：在 `status in (401, 403, 413)` 且 `self.headers.get("Expect")` 或尚未读体时跳过排空并显式 `self.close_connection = True`、`Connection: close`。
- **CC 判定**：成立，修复前 8 秒内没有响应。未采用“跳过排空”的建议，因为在 Windows 上可能导致连接重置、客户端收不到 401/403；改为先回复，再限时排空（最多 5 秒）。
- **回归测试**：`test_refusal_does_not_wait_for_the_body`、`test_refusal_reaches_a_client_that_sends_a_large_body`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P2-01：`cmd_import` 批量写入失败无回滚与输入 dict 副作用
- **级别**：P2 | **状态**：已修复（`pop` 部分不成立）
- **地址**：`src/benchlog/cli.py#L67-L95`
- **根因**：`cmd_import` 虽先预校验全部记录，但在循环 `save_record()` 中途遇到磁盘错误/权限错误时不回滚已写入记录；`load_submissions()` 调用 `item.pop("images", [])` 修改原始解析对象。
- **修复方向**：记录已写入文件列表或在文档中说明非事务性导入；改用 `item_copy = {k: v for k, v in item.items() if k != "images"}` 避免原地修改。
- **CC 判定**：缺少回滚成立，现在中途失败会撤销本次全部写入。`item.pop` 不成立：它只修改函数内刚解析出的数据，没有外部影响，保持原样。
- **回归测试**：`test_import_failing_midway_leaves_nothing`
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### BLG-P2-02：根 README 测试数与手机链路状态说明过时
- **级别**：P2 | **状态**：已修复
- **地址**：`README.md`、`../README.md#L14`
- **根因**：根 `README.md` 仍写 `144 项测试通过`，当前实跑为 `196 passed`。
- **修复方向**：修理完成后更新根 `README.md` 测试数；保留“手机真机与 Tailscale 链路尚未实测”的诚实声明。
- **CC 判定**：成立。经用户同意，已将根 `README.md` 的 `144 项测试通过` 改为 `221 项测试通过`；“手机真机与 Tailscale 链路尚未实测”仍然属实，予以保留。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / 回归测试不适用

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；依赖仅 Python 标准库与 PyYAML（MIT）。前端为原生零构建离线 HTML/CSS/JS + 内联 SVG，**零外部 CDN**。
- **版权与隐私**：
  - 源码中已通过 `_damage_reason()` 主动过滤 `OSError` 本地绝对路径，且显式区分 `measured` / `simulation` / `calculation` / `mock_demo` 数据来源。
  - 已追踪文件未发现个人姓名、邮箱、电话或硬编码令牌。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。

## 5. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**221 passed in 38.48s**（`EXIT=0`）。Round 1 全部 26/26 `[x]` 已收口（含根 `../README.md#L14` 测试数已更新为 `221`）。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `BLG-R2-P1-01` | P1 | 待CC复现修理 | `src/benchlog/server.py#L64-L66` | `_disposition_params()` 未处理引号前转义反斜杠 `\\` 导致后续参数被吞噬，且拒绝 RFC 7578 无引号参数 `name=payload`（**已实测复现**） |
| `BLG-R2-P2-01` | P2 | 待CC评估 | `src/benchlog/server.py`, `src/benchlog/report.py#L426` | `_CSP_REPORT` 锁定当前 `_HTML_JS` 的 `SCRIPT_HASH`，未来修改 `_HTML_JS` 后通过服务查看历史 `report.html` 时其内联脚本将被 HTTP CSP 拦截 |

### BLG-R2-P1-01：`_disposition_params()` 转义反斜杠与无引号参数缺陷
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/benchlog/server.py#L64-L66`
- **根因**：`re.findall(r'(\w+)="((?:\\"|[^"])*)"', text)` 未将 `\\` 视为转义反斜杠，`filename="dir\\"` 会把闭合双引号误判为转义引号并继续吞噬后续参数；同时不支持 RFC 7578 合法的无引号 token 参数（如 `name=payload`）。
- **最小复现**（已实测）：
  - `_disposition_params(b'Content-Disposition: form-data; name="image"; filename="dir\\\\"; extra="x"')` 返回 `{'name': 'image', 'filename': 'dir\\"; extra='}`；
  - `_disposition_params(b'Content-Disposition: form-data; name=payload')` 返回 `{}`。
- **修复方向**：改用 `((?:\\.|[^"\\])*)` 并反转义 `\\` 与 `\"`，同时支持无引号 token 参数（`[^\s;"=]+`）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BLG-R2-P2-01：历史报告内联脚本受当前版本 `SCRIPT_HASH` 绑定影响
- **级别**：P2 | **状态**：待CC评估
- **地址**：`src/benchlog/server.py`、`src/benchlog/report.py#L426`
- **根因**：`_CSP_REPORT` 在响应头中锁定当前源码 `_HTML_JS` 的 SHA-256 哈希。未来升级改动 `_HTML_JS` 后，通过 `/files/reports/...` 打开旧版生成的历史 `report.html` 时，尽管报告自身 `<meta>` CSP 与其脚本匹配，仍会被 HTTP 响应头中的新哈希拦截。
- **修复方向**：可记录历史哈希白名单，或在升级 `_HTML_JS` 时提示重新生成历史报告 / 改用报告目录独立的静态脚本策略。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
