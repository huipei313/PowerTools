# RadarFlow 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试 + 最小复现脚本验证（未修改任何源码或测试）
> 目标：供 CC 逐条复现、判断并修复后勾选跟踪。

## 1. 当前工作区快照

- **Git 差异**：17 个已修改文件（`+251 / -64`），无额外未跟踪源码文件。
- **实跑验证**：
  - `uv run pytest -q --tb=short`：**160 passed in 3.49s**（`EXIT=0`）。
  - 已用 `.venv\Scripts\python.exe` 实测复现 `RFL-P0-01`、`RFL-P1-01`。
- **上一轮状态**：RadarFlow 待转 CC 修理。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `RFL-P0-01` | P0 | 成立，已修复 | `src/radarflow/secrets.py#L11-L39` | 凭据脱敏规则漏检 `password=`、`secret_key:`、`bot_token=`、`aws_secret_access_key=`（**4 类均已实测漏报**） |
| `RFL-P1-01` | P1 | 成立，已修复 | `src/radarflow/audit.py#L66-L71,L98-L103` | `_parse_number()` 拒绝 `.5 V` 前导小数点写法（**已实测复现**）；`_same()` 不做单位换算 |
| `RFL-P1-02` | P1 | 成立，已修复 | `src/radarflow/audit.py#L263-L265` | 自审拦截仅限同一候选值；采集者 A 仍可作为 `audit` 否决同字段竞争候选 B |
| `RFL-P1-03` | P1 | 成立，已修复 | `src/radarflow/radar.py#L181-L183` | `daily_radar` 对审核意见冲突（`confirmed`+`rejected`）直接按 `audit_rejected` 丢弃，未记录 `audit_split` |
| `RFL-P1-04` | P1 | 成立，已修复 | `src/radarflow/config.py#L21`, `src/radarflow/urls.py#L61` | `_DOMAIN` 放行 `127.0.0.1` 等纯数字 IP，但 `safe_url()` 始终拒绝，导致配置错误静默吞掉全部来源 |
| `RFL-P1-05` | P1 | 部分成立，已加提醒 | `src/radarflow/cli.py#L48`, `workflows/*.workflow.js` | `make_plan()` 将本机绝对路径写入计划 JSON（`out/` 不可外发）；真实联网 Workflow 尚未实跑 |
| `RFL-P2-01` | P2 | 现象属实，算法不改 | `src/radarflow/audit.py#L215-L220` | 容差分组仅与组内最小值比较，链式数据如 `[10.0, 10.4, 10.8]`（5%）会产生非传递拆分 |
| `RFL-P2-02` | P2 | 部分成立，已加提醒 | `src/radarflow/radar.py#L100-L108,L218` | `mock` 运行配合 `--commit-history` 会把虚构记录写入共享历史文件；缺失 `data_kind` 的旧条目同时屏蔽 `mock`/`web` |
| `RFL-P2-03` | P2 | 成立，未改 | `README.md`, `../README.md#L15` | 根 README 仍写 `130 项测试通过`，与实跑 `160 passed` 不同步 |

## 3. 问题详情（供 CC 逐条复现修理）

### RFL-P0-01：凭据检测/脱敏规则漏检多类高频明文密钥赋值
- **级别**：P0 | **状态**：成立，已修复
- **地址**：`src/radarflow/secrets.py#L11-L39`
- **根因**：`_CREDENTIAL_NAMES` 仅列出 `app_secret|client_secret|api_?key|access_token|tenant_access_token|refresh_token|webhook_secret|private_token|auth_token`，遗漏了常见键名如 `password`、`passwd`、`secret_key`、`bot_token`、`aws_secret_access_key`、`api_secret`、`db_password` 等。
- **最小复现**（已在 `.venv` 实测）：
  ```python
  from radarflow.secrets import contains_secret
  for s in [
      "password=MySuperSecret123",
      "secret_key: abcdef1234567890",
      "bot_token=1234567890abcdef",
      "aws_secret_access_key=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
  ]:
      print(s, "->", contains_secret(s))
  ```
  实际输出：以上 4 条全部返回 **`False`**。
- **修复方向**：扩展 `_CREDENTIAL_NAMES` 覆盖 `password|passwd|secret(?:_?key)?|api_?secret|bot_?token|aws_secret_access_key|client_?token|session_?token|signing_?secret`（注意避免误伤文档中的普通词如 `secret` 无赋值或 `password=placeholder` 测试夹具，保留现有假阳性测试通过并补齐上述 4 类回归测试）。
- **CC 结论（2026-12-27）**：4 类均复现，另发现 `db_` 前缀、驼峰写法和中文“密码：”也漏检，一并覆盖。普通文字里的 `password: 说明`、占位符不会误伤，已加反例测试。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P1-01：`_parse_number()` 拒绝 `.5 V` 且不做基本单位归一化比较
- **级别**：P1 | **状态**：成立，已修复
- **地址**：`src/radarflow/audit.py#L66-L71`、`src/radarflow/audit.py#L98-L103`
- **根因**：正则 `([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?...)` 要求小数点前至少有一位数字，拒绝 `.5 V`；`_same()` 要求单位字符串完全相等，`"100 mA"` 与 `"0.1 A"` 被判定为相互冲突。
- **最小复现**（已在 `.venv` 实测）：
  ```python
  from radarflow.audit import _parse_number
  _parse_number(".5 V")  # ValueError: 不是有效数值
  ```
- **修复方向**：正则支持 `(?:\d+(?:\.\d+)?|\.\d+)`；对常见 SI 前缀工程单位（`mA`/`A`、`mV`/`V`、`kHz`/`MHz`/`Hz`、`mW`/`W` 等）在比较前做显式安全换算或增加清晰冲突提示，注意不要把无量纲或歧义前缀（如 `M` vs `m`）误换算。
- **CC 结论（2026-12-27）**：支持 `.5 V`；V/A/W/Hz/F/H/Ω/s 等按区分大小写的 SI 前缀换算。自查另发现更严重的问题：原先统一转小写，`5 mW` 与 `5 MW` 被当成同一数值，已修复。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P1-02：交叉审核自审拦截存在“否决竞品候选”旁路
- **级别**：P1 | **状态**：成立，已修复
- **地址**：`src/radarflow/audit.py#L263-L265`
- **根因**：`if agent in group.agents:` 仅阻止采集者审核自己提交的那个候选值组 `group`，未检查该 `agent` 是否已在同一 `(entity, field)` 下提交过其他竞争候选值。采集者 A 可以通过 `audit` 身份对采集者 B 的不同取值打 `rejected`，变相操纵核验结论。
- **最小复现**：构造 `collector-a` 提交 `(e1, f1, "10")`、`collector-b` 提交 `(e1, f1, "12")`，随后 `collector-a` 以 `kind: audit` 否决 `(e1, f1, "12")`。实际：`rejected` 被采纳，`"10"` 自动胜出变为 `verified`。
- **修复方向**：在 `apply_audits()` 中记录每个 `(entity, field)` 的全部采集者集合 `cell_agents`，阻止任一曾参与该单元格采集的 `agent` 对该单元格执行审核（或至少记录 `self_audit` 并忽略）。
- **CC 结论（2026-12-27）**：提交过该单元格取值的采集者，其审核一律忽略并记入 `self_audit`。更正：默认配置下只有否决时结果仍是“待核对”，还要另有 Agent 确认 `10` 才会变成已核验。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P1-03：`daily_radar` 未区分审核意见冲突（`audit_split`）与一致否决
- **级别**：P1 | **状态**：成立，已修复
- **地址**：`src/radarflow/radar.py#L181-L183`
- **根因**：`if "rejected" in audit:` 直接丢弃条目并标为 `audit_rejected`，即使另一位独立审核者给出了 `confirmed`。这与 `audit.py#L44-L45` 的 `split` 语义不一致。
- **最小复现**：为同一条 `daily_radar` 链接提供 `auditor-1: confirmed` 和 `auditor-2: rejected` 两条审核记录并运行 `radar.build()`。
- **修复方向**：在 `DROP_REASONS` 中新增 `audit_split: "审核意见相互矛盾"`，当 `"confirmed" in audit and "rejected" in audit` 时仍保守过滤，但以 `audit_split` 记录原因和双方理由。
- **CC 结论（2026-12-27）**：新增 `audit_split`，仍保守过滤，并列出双方名称与理由。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P1-04：配置 `_DOMAIN` 正则允许纯数字 IP，导致与 `safe_url()` 冲突
- **级别**：P1 | **状态**：成立，已修复
- **地址**：`src/radarflow/config.py#L21`、`src/radarflow/urls.py#L61`
- **根因**：`config.py` 中 `_DOMAIN = re.compile(r"(?:[a-z0-9_-]+\.)+[a-z0-9-]+")` 会接受 `127.0.0.1`、`10.0.0.1` 等纯数字 IP；而 `urls.py` 的 `safe_url()` 明确拒绝 IP 地址且要求 TLD 至少含字母。配置可通过 `validate`，但运行时所有来源都被静默丢弃。
- **最小复现**：在主题 YAML 的 `verification.allowed_domains` 或 `sources[].domains` 中填入 `"127.0.0.1"`，运行 `radarflow validate`。
- **修复方向**：将 `config.py` 的 `_DOMAIN` 收紧为与 `urls.py` 一致的域名规则（末段 TLD 以字母开头/非纯数字 IP），在 `validate` 阶段即报错。
- **CC 结论（2026-12-27）**：`config.py` 与 `urls.py` 改用同一个域名校验函数，`validate` 阶段即报错；中文域名现在也能配置。更正：原先并非静默，实体核验记入日志，雷达记为 `off_domain` 或 `bad_url`。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P1-05：`make_plan()` 输出包含本机绝对路径及真实联网 Workflow 未验证
- **级别**：P1 | **状态**：部分成立，已加提醒
- **地址**：`src/radarflow/cli.py#L48`、`workflows/daily_radar.workflow.js`、`workflows/entity_audit.workflow.js`
- **根因**：`make_plan()` 输出 `topic_path.resolve().as_posix()` 与 `run_dir.resolve().as_posix()` 绝对路径。若用户误将 `out/` 或计划 JSON 提交/分享，会泄露本地用户名与目录结构。此外目前所有验证均为合成数据，真实联网 Claude Workflow 尚未实跑。
- **修复方向**：在 `workflows/README.md` 与 `cli.py` 帮助中明示计划 JSON 仅限本地使用（勿外发/提交），必要时提供 `--relative-paths` 选项；保持对真实联网 Workflow 未实跑的诚实标注。
- **CC 结论（2026-12-27）**：只有计划 JSON 含绝对路径，5 种报告输出都不含，已加测试。不提供 `--relative-paths`：子 Agent 的 Write 工具要求绝对路径。帮助、命令行和文档均已提醒。真实联网 Workflow 仍未实跑。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P2-01：容差分组非传递性导致链式数值被拆分
- **级别**：P2 | **状态**：现象属实，算法不改
- **地址**：`src/radarflow/audit.py#L215-L220`
- **根因**：排序后仅与每组首个（最小）值比较容差，`[10.0, 10.4, 10.8]` 在 `tolerance_pct: 5` 下会将 `10.8` 单独拆成第二组并触发冲突，即使相邻两值误差均 `< 5%`。
- **修复方向**：在文档/日志中明确“以组内首值（最小值）为基准”，或按工程需求提示边缘值接近容差阈值。
- **CC 结论（2026-12-27）**：以最小值为基准是有意设计：若逐个相连合并，一串相近数值可以把 10 和 20 并成一组。冲突日志现在会说明原因，README 与模板注释已写明基准。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P2-02：`mock` 运行写入共享历史文件及旧条目无 `data_kind`
- **级别**：P2 | **状态**：部分成立，已加提醒
- **地址**：`src/radarflow/radar.py#L100-L108`、`src/radarflow/radar.py#L218`
- **根因**：`--commit-history` 在 `data_kind == "mock"` 时也会把虚构记录追加到同一 `history.json`；且 `e.get("data_kind", kind) == kind` 会让缺乏 `data_kind` 的历史条目同时匹配 `mock` 和 `web`。
- **修复方向**：`mock` 模式下默认禁止写入正式历史文件（或要求显式 `--allow-mock-history`），旧条目缺失 `data_kind` 时按更保守策略处理并打印提醒。
- **CC 结论（2026-12-27）**：“mock 污染 web”不成立：条目按 `data_kind` 隔离，已有回归测试。因此不禁止写入。旧条目对两者都去重是保守设计（宁可少推，不重复推送）；两种情况命令行都会提醒。
- **跟踪**：`[x] CC复现确认` / `[x] 已处理` / `[x] 回归测试通过`

### RFL-P2-03：根 README 测试数量未同步
- **级别**：P2 | **状态**：成立，未改
- **地址**：`README.md`、`../README.md#L15`
- **根因**：根 `README.md` 仍写 `130 项测试通过`，当前实跑为 `160 passed`。
- **修复方向**：修理完成后同步更新根 `README.md` 与子项目 `README.md`。
- **CC 结论（2026-12-27）**：根 README 不在本轮允许修改的范围内。子项目 README 不写测试数量，无需同步。
- **跟踪**：`[x] CC复现确认` / `[ ] 已处理` / `[ ] 回归测试通过`

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；依赖精简（PyYAML），看板为纯原生离线单文件 HTML（含 SHA-256 CSP 哈希），**零外部 CDN**。
- **版权与隐私**：
  - `tests/test_audit.py` 中的 `pw@a.com` 为合成测试夹具，非真实个人邮箱。
  - 飞书输出仅生成 `dry-run` 预览 JSON，不含真实 Webhook/Token 或发送代码。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。

## 5. CC 自查新增（2026-12-27，均已复现、修复并加回归）

| 编号 | 问题 | 处理 |
|---|---|---|
| `CC-01` | `5 mW` 与 `5 MW`、`Mb/s` 与 `MB/s` 被当成同一数值 | 单位区分大小写 |
| `CC-02` | `1.2万人` 与 `12,000 人` 被判为冲突 | 换算 `万`、`亿` 等数量级 |
| `CC-03` | RSS 日期无法识别，旧闻绕过时间窗口 | 支持 RSS `pubDate` 格式 |
| `CC-04` | 条目因 `max_per_source` 落选后，其他来源的同一条新闻也被当成重复丢弃 | 只有入选条目参与本批去重 |
| `CC-05` | 两个不同凭据脱敏后变得相同，“[已脱敏]”可成为已核验的取值 | 含凭据的取值视为无效 |
| `CC-06` | MOCK 飞书卡片只在页脚标注；待核对字段不写原因 | 标题加“【MOCK】”，字段附原因 |

第 1 节的快照是 agy 审计时的状态。处理后实跑 `uv run pytest`：**204 passed**（Python 3.14 与 3.12）。未提交。

## 6. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**204 passed in 4.15s**（`EXIT=0`）。Round 1 共 25/27 `[x]`，仅剩 `RFL-P2-03`（根 `../README.md#L15` 测试数 `130` → `204`）未同步。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `RFL-R2-P0-01` | **P0** | 待CC复现修理 | `src/radarflow/secrets.py#L14,L38-L39` | JSON 带引号的 `password` / `secret` / `pwd`、`token` 赋值及纯字母 `password:` 全部绕过 `contains_secret()` 与 `redact()`（**已实测漏报**） |
| `RFL-R2-P2-01` | P2 | 待CC评估 | `src/radarflow/audit.py#L225,L246-L250` | `apply_audits()` 循环前快照 `collectors`，同批次审核者可先否决采集值再以 `confirmed` 提出新值（仅 `require_audit=False` 时会直接胜出） |

### RFL-R2-P0-01：`secrets.py` JSON 凭据与 `token` 漏检绕过（最高优先级）
- **级别**：P0 | **状态**：待CC复现修理
- **地址**：`src/radarflow/secrets.py#L14,L38-L39`
- **根因**：第 38 行 `_PASSWORD_NAMES` 正则漏掉字段名后的可选引号 `[\"']?`（对比第 37 行 `_CREDENTIAL_NAMES` 带有该可选引号）；裸字段名 `token` 未纳入任何名单；冒号形式强制要求值含数字。因 RadarFlow 输入输出均为 JSON（`result.json`、`feishu_*.json`、Agent JSON），带双引号的凭据键值对将 100% 绕过检测。
- **最小复现**（已实测，`contains_secret()` 全部返回 `False`）：
  - `'{"password": "MySuperSecret123"}'`
  - `'{"secret": "TopSecret999"}'`
  - `'{"pwd": "Admin12345"}'`
  - `'{"token": "abcdef1234567890"}'`
  - `'token=abcdef1234567890'`
  - `'password: SuperSecretOnlyLetters'`
- **修复方向**：第 38 行在 `_PASSWORD_NAMES` 后补 `[\"']?`；补充带上下文的 `token` 匹配；允许非占位纯字母长密码/密钥；补充 JSON 凭据回归测试（保留既有防误伤反例测试）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### RFL-R2-P2-01：`apply_audits()` 循环前快照 `collectors`
- **级别**：P2 | **状态**：待CC评估
- **地址**：`src/radarflow/audit.py#L225,L246-L250`
- **根因**：`collectors` 在循环前一次性快照，未随审核者新增候选值动态更新。同一审核者可在同批次内先否决原采集值再 `confirmed` 提出新值。默认 `require_audit=True` 时新值仍需他人二次审核，无危害；仅在 `require_audit=False` 下会直接胜出。
- **修复方向**：若需兼顾 `require_audit=False` 场景，将审核者新增候选值同步计入该单元格的 `collectors` 或单独记录 `audit_new_value` 强制需要独立复核。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
