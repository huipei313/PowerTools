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
3. 由另一个 Agent 确认；采集者不能审核自己提交的取值（`require_audit: false` 可关闭“必须确认”）。
4. 没有其他带来源且未被否决的不同取值。

等价写法（`www`、跟踪参数、日期格式、千分位、容差内的数值）视为一致。未通过的候选值保留在报告和看板中，标为“未核验”。

**资讯雷达**：去重依据是规范化链接和标题相似度，数字不同的标题（例如 1.2 与 1.3）不视为重复。要点或日期缺失时显示“待核对”；没有有效原文链接的条目不入选。每个被过滤的条目都会记录原因。

## 飞书预览

RadarFlow **不含任何联网或发送代码**，也不读取环境变量。预览文件的 `payload` / `payloads` 是可供你自行发送的内容：

- 卡片只使用纯文本元素，避免网页内容注入 `@所有人`。超过 20 KB 时会截断并注明剩余条数。
- 多维表格的列名可用 `output.bitable_columns` 修改，所有列按“文本”类型生成。

主题中出现疑似 Webhook、Token 或密钥会直接报错；Agent 输出中出现则脱敏并记入日志。检测基于常见格式，不能保证识别所有凭据。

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

## 已知边界

- “可靠来源”是结构检查加 Agent 审核，CLI 不会打开网页。重要结论请人工点开来源复核。
- 看板的“已跟进”保存在当前浏览器的 `localStorage` 中，换浏览器或清除数据后会丢失。
- 飞书 JSON 未在真实飞书环境中发送验证。
