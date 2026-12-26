# SpiceLab

不限电路拓扑的通用 LTspice 自动化实验与参数寻优框架：只要提供任意 `.cir` 网表和一份 `experiment.yaml`，即可完成参数网格扫描、蒙特卡洛与最坏角分析、寄生参数控制变量消融，以及自动寻优并吸附 E24/E96 标准阻容值复跑验证。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
SpiceLab/
├── pyproject.toml
├── README.md
├── PROMPT.md
├── src/spicelab/   # 网表解析、%TEMP% 隔离调度器、4 种实验模式、E24/E96 吸附与 HTML 报告
├── examples/       # 2 个通用开箱即用示例网表与 experiment.yaml
└── tests/          # 单元测试与 LTspice 端到端 smoke test
```

## 快速启动

待 Claude 完成实现后在此补充 CLI 命令与示例报告路径。
