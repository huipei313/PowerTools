# RadarFlow — Claude Code 构建任务书

请先阅读 `../CLAUDE.md`，严格遵守**凭据安全（绝不硬编码或打印 Token/Webhook，默认 `dry-run`）**、**隐私保护**、**查不到统一标“待核对”，严禁编造**以及零构建纯离线 HTML 看板规范。

## 目标

在当前目录 `D:\PowerTools\RadarFlow\` 设计并实现一个通用、配置驱动的「多 Agent 信息核验与情报雷达框架（RadarFlow）」，换一份 `topics/*.yaml` 即可复用于任何领域（如公司调研、比赛盯梢、技术动态、开源项目追踪等）。

## 必须实现的功能

### 1. 声明式主题配置（`topics/*.yaml`）支持两种通用模式
- **模式 A（实体深度核验，`entity_audit`）**：定义实体列表与待核查字段（如官网 URL、开放时间、关键门槛、核心指标等），输入来自并发采集 Agent 的 JSON 结果并经过交叉审核校验字段：
  - 无可靠来源 URL 或核验未通过的一律标为“待核对”，保留冲突/差异日志；
  - 生成差异报告（`diff_report.md`）+ 可按状态/优先级/关键词筛选的离线交互 HTML 看板（含 `localStorage` 跟进状态勾选）。
- **模式 B（周期资讯雷达，`daily_radar`）**：按关注源、关键词、排除规则、去重历史与条数上限过滤候选条目，输出极简 **3 行摘要卡片**（`【标签】标题` + 核心要点 + 原文链接）。

### 2. 通用输出适配器
- Markdown 文件渲染器
- 零构建、纯离线交互式 HTML 看板生成器（无外部 CDN）
- 可选飞书消息卡片 / 多维表格记录 JSON 模板适配器：**默认 `dry-run` 输出预览文件，绝不自动发送、绝不硬编码或回显密钥**。

### 3. 通用模板与多 Agent 编排脚本
- `topics/template_entity_audit.yaml`（纯通用示例占位，不含真实隐私信息）
- `topics/template_daily_radar.yaml`
- `workflows/` 下提供可直接复制调用的 Claude Workflow 多 Agent 编排模板（并发调研子 Agent → 交叉审核 Agent → 调用本地 `radarflow render` 产出报告）及调度配置说明（如定时任务提示词模板 / Windows 任务计划说明）。

## 验收与交付

1. 使用合成 JSON 输入夹具完整跑通 CLI 的校验、去重、核验合并、Markdown / HTML 看板渲染与飞书 `dry-run` JSON 生成。
2. 编写并跑通 `pytest`（覆盖两种模式 YAML 校验、去重与排除规则、缺来源自动标“待核对”、HTML 转义防 XSS、飞书 `dry-run` 无密钥泄露）。
3. 补齐 `README.md` 并更新 `../README.md` 中的项目状态。
