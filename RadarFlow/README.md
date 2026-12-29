# RadarFlow

通用、配置驱动的多 Agent 信息核验与情报雷达框架。换一份 `topics/*.yaml` 即可用于公司调研、比赛盯梢、技术动态、开源项目追踪等主题。

- **当前状态**：已完成（合成数据验证；真实联网 Workflow 尚未实跑）
- **任务说明**：[PROMPT.md](PROMPT.md) · **全局规范**：[../CLAUDE.md](../CLAUDE.md) · **编排与调度**：[workflows/README.md](workflows/README.md)

| 模式 | 作用 | 主要输出 |
|---|---|---|
| `entity_audit` | 合并多个采集 Agent 的结果，经交叉审核后逐字段判定“已核验”或“待核对” | `diff_report.md`、`dashboard.html` |
| `daily_radar` | 按关注源、关键词、排除规则、去重历史和条数上限筛选资讯 | `radar.md`（3 行卡片）、`dashboard.html` |

两种模式都会生成 `result.json`，以及飞书消息卡片和多维表格的 `*.dryrun.json` 预览。

## 快速开始

需要 Python 3.11+ 和 `uv`。在本目录执行：

```powershell
uv sync
```

```powershell
uv run radarflow render topics/template_entity_audit.yaml --input examples/entity_audit --now 2026-01-10T08:00:00
```

```powershell
uv run radarflow render topics/template_daily_radar.yaml --input examples/daily_radar/input --history examples/daily_radar/history.json --now 2026-01-10T08:00:00
```

结果在 `out/<主题 id>/`，双击 `dashboard.html` 即可离线查看。示例全部是合成数据，输出会标注“MOCK 演示数据”。

运行测试：

```powershell
uv run pytest
```

## 演示流程（约 3 分钟）

先运行上面两条 `render` 命令，然后依次展示：

1. **配置驱动**：打开 `topics/` 的两个模板，说明换一份 YAML 就能换主题，引擎代码不用改。
2. **实体核验**：打开 `out/template-entity-audit/dashboard.html`。实体 A 全部已核验；展开实体 B 的“来源与候选值”，可以看到冲突的取值、来源和审核理由；实体 C 查不到的内容保持“待核对”。
3. **资讯雷达**：打开 `out/template-daily-radar/dashboard.html`。11 条候选只留下 3 张卡片，“过滤日志”写明其余 8 条的去向。
4. **飞书预览**：打开 `feishu_card.dryrun.json`，说明默认只预览、不发送。

用于简历或面试时，可以如实说“多 Agent 采集与交叉审核的编排、规则引擎、离线看板和飞书 dry-run 已实现，并用合成数据测试”。在你自己实跑之前，不要说“已联网运行”“已接入飞书”，也不要把示例数字当成真实效果。

## 命令

| 命令 | 作用 |
|---|---|
| `radarflow validate <主题> [--input …]` | 校验主题，可同时校验 Agent 输出的 JSON |
| `radarflow plan <主题> [--output 文件]` | 把主题导出为 Workflow 的 `args` |
| `radarflow render <主题> --input …` | 核验合并或去重过滤，并生成全部输出 |

`render` 的常用选项：`--out` 指定输出目录；`--formats` 只生成部分格式；`--history` 指定去重历史；`--commit-history` 才会把本次入选条目写入历史。`--input` 可以是多个文件，也可以是目录。出错时退出码为 2，且不写入任何输出。

## 主题配置

从 [topics/template_entity_audit.yaml](topics/template_entity_audit.yaml) 或 [topics/template_daily_radar.yaml](topics/template_daily_radar.yaml) 复制，每个配置项都有注释。写错的键名、类型或重复 id 会一次性全部报出。

## Agent 输出的 JSON

所有文件共用同一层信封：

```json
{"schema_version": 1, "kind": "collect", "topic": "主题 id", "agent": "collector-1", "data_kind": "web", "records": []}
```

`data_kind` 必填：`mock` 为合成数据，`web` 为联网采集。只要有一个文件是 `mock`，整份报告都会标为 MOCK。

| `kind` | 模式 | 每条记录 |
|---|---|---|
| `collect` | 实体核验 | `entity`、`field`、`value`、`sources`（`url`、`title`、`quote`、`accessed_at`）、`note` |
| `audit` | 实体核验 | `entity`、`field`、`value`（被审核的取值）、`verdict`、`reason`、`sources` |
| `radar` | 资讯雷达 | `source`、`title`、`url`、`published_at`、`summary` |
| `audit` | 资讯雷达 | `url`、`verdict`、`reason` |

`verdict` 为 `confirmed`、`rejected` 或 `uncertain`。完整样例见 [examples/](examples/)。

## 判定规则

**实体核验**：一个取值同时满足以下条件才是“已核验”，否则显示“待核对”并写明原因：

1. 有可靠来源：公开的 http/https 网页，不是 IP、保留/示例域名、屏蔽域名，也不含凭据；开启 `require_quote` 时还须有原文摘录。
2. 不同域名的来源数达到 `min_sources`。
3. 由另一个 Agent 确认；为某个字段提交过取值的采集者，不能审核该字段的任何取值，包括否决别人的（`require_audit: false` 可关闭“必须确认”）。
4. 没有其他带来源且未被否决的不同取值。

等价写法（`www`、跟踪参数、日期格式、千分位、`万`/`亿`，以及 V、A、W、Hz、F、H、Ω、s、Wh、Ah、VA 的常用前缀，如 `100 mA` 与 `0.1 A`）视为一致。其他单位不换算，短单位区分大小写（`Mb` 不等于 `MB`）。容差内的不同数值也按一致处理，但会记入差异日志，并显示审核者实际确认的那个数值。容差以同组最小值为基准，不会逐个相连：容差 5% 时，10.0 与 10.4 合并，10.8 另成一组并报冲突。未通过的候选值保留在报告和看板中，标为“未核验”。

**资讯雷达**：去重依据是规范化链接和标题相似度，数字不同的标题（例如 1.2 与 1.3、第一期与第二期）不视为重复。要点或日期缺失时显示“待核对”；没有有效原文链接的条目不入选。每个被过滤的条目都会记录原因；审核者意见相反时同样不入选，并列出双方理由。

审核者同样不能审核自己提交的条目。`verdict` 写错、链接对不上或自审的记录会被忽略，并列在“被忽略的审核记录”中。

日期接受 `2026-01-09`、`2026/1/9`、`2026年1月9日` 和 RSS 的 `Fri, 09 Jan 2026 08:00:00 GMT`；资讯只写到月份时视为日期待核对，不做时间窗口过滤。

## 飞书预览

RadarFlow **不含任何联网或发送代码**，也不读取环境变量。预览文件的 `payload` / `payloads` 是可供你自行发送的内容：

- 卡片只使用纯文本元素，避免网页内容注入 `@所有人`。超过 20 KB 时会截断并注明剩余条数。
- 待核对字段会附上原因；MOCK 数据的卡片标题以“【MOCK】”开头。
- 多维表格的列名可用 `output.bitable_columns` 修改，所有列按“文本”类型生成。

只复制卡片本体（不含 `dry_run` 等说明字段）到剪贴板：

```powershell
(Get-Content -Raw -Encoding UTF8 out\template-daily-radar\feishu_card.dryrun.json | ConvertFrom-Json).payload.card | ConvertTo-Json -Depth 20 | Set-Clipboard
```

主题中出现疑似 Webhook、Token 或密钥会直接报错；Agent 输出中出现则脱敏并记入日志。控制字符、零宽字符和文字方向控制符会先被清除。检测基于常见格式，不能保证识别所有凭据。

## 目录结构

```text
RadarFlow/
├── src/radarflow/
│   ├── config.py        # 主题 YAML 校验
│   ├── inputs.py        # Agent JSON 读取、校验与脱敏
│   ├── audit.py         # 模式 A：核验合并
│   ├── radar.py         # 模式 B：过滤、去重、历史
│   ├── urls.py          # URL 安全检查与规范化
│   ├── secrets.py       # 凭据检测与脱敏
│   ├── render/          # Markdown / HTML / 飞书 dry-run
│   ├── templates/       # 看板的原生 HTML、CSS、JS
│   └── cli.py
├── topics/              # 两种模式的主题模板
├── examples/            # 合成输入夹具
├── workflows/           # Workflow 脚本、提示词、调度脚本与说明
└── tests/
```

`out/`（输出）和 `state/`（去重历史）不纳入 Git。

## 使用提醒

**结论**

- “已核验”只表示有来源且经过另一个 Agent 确认，CLI 不会打开网页。重要结论请人工点开来源复核。
- Agent 名称取自输入文件，程序无法识别同一个 Agent 换名自审。请让采集和审核使用不同的 Agent。
- `min_sources` 按完整域名计数，同一网站的两个子域名会算作两个来源。
- 出现“被忽略的审核记录”时，对应条目等于没有审核过，请检查审核 Agent 的输出。

**资讯雷达**

- 加了 `--commit-history` 后，已入选的条目会记入历史；用同样的输入再跑一次，它们会被过滤，原报告也会被覆盖。请先预览，确认后只提交一次。
- MOCK 和联网数据的去重历史互不影响；没有 `data_kind` 的旧历史条目对两者都生效，命令行会提醒条数。
- 英文关键词按整词匹配：`release` 不会命中 `released`，`STM32` 会命中 `STM32H7`。
- 标题完全相同的周期性栏目（例如每期都叫“每周更新”）在 `history_days` 内只会入选一次。

**输出与安全**

- 用 `--formats` 只生成部分格式时，目录里以前的文件不会删除，命令行会提醒哪些没有更新。
- `radarflow plan` 的输出含本机绝对路径，请勿外发或提交；报告、看板和飞书文件不含这些路径。
- 凭据检测可能漏检或误判。把报告或飞书 JSON 发给别人之前，请自己再看一遍。
- 看板的“已跟进”保存在当前浏览器的 `localStorage` 中，换浏览器或清除数据后会丢失。

**尚未验证**

- 真实 Agent 联网采集、`claude` 命令行定时运行、飞书 JSON 在真实飞书环境中的显示。
