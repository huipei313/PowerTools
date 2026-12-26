# BenchLog

通用硬件实验台测试归档与对比报告工具（不限电源、MCU 或任何电子项目）：通过 `test_plan.yaml` 定义任意测试项与自动派生公式，提供适配手机端局域网 / Tailscale 录入的轻量 Web 界面，规范归档照片与 JSON，并一键输出带图的 Markdown 报告、理论/仿真 vs 实测偏差图与 AI 看图排错 Prompt。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
BenchLog/
├── pyproject.toml
├── README.md
├── PROMPT.md
├── src/benchlog/   # 计划解析、安全公式计算、归档、SVG/HTML 图表与报告/Prompt 生成器
├── web/            # 零构建纯离线手机友好录入页面
├── examples/       # test_plan.yaml 示例与 MOCK DEMO 假数据演示项目
└── tests/          # 自动化单元测试与全流程端到端测试
```

## 快速启动

待 Claude 完成实现后在此补充 CLI 命令与 Tailscale 手机录入步骤。
