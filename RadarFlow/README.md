# RadarFlow

通用、配置驱动的多 Agent 信息核验与情报雷达框架：通过 `topics/*.yaml` 定义任意主题，支持「模式 A：实体深度核验与交互看板」和「模式 B：周期去重精简雷达」，并支持 Markdown / 离线 HTML 看板 / 可选飞书卡片 `dry-run` 预览输出。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
RadarFlow/
├── pyproject.toml
├── README.md
├── PROMPT.md
├── src/radarflow/   # 配置校验、结果去重/合并、输出适配器（Markdown / HTML 看板 / 飞书 dry-run）
├── topics/          # 通用模板配置（template_entity_audit.yaml / template_daily_radar.yaml）
├── workflows/       # 可复制调用的 Claude Workflow 多 Agent 编排模板脚本
└── tests/           # Schema 校验、去重过滤、看板渲染与 dry-run 适配器 pytest
```

## 快速启动

待 Claude 完成实现后在此补充 CLI 命令与 Workflow 调用方式。
