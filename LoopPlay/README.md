# LoopPlay

纯前端、零构建、离线即用的通用「电力电子环路与波形交互游乐场」：支持常见电源拓扑与自定义 S 域 / Z 域传递函数、PI / Type II / Type III / 离散 Tustin 补偿器、Middlebrook 输入滤波器稳定判据、60fps 联动 Bode/零极点/负载阶跃图、随机调参闯关模式与 Web Audio API 波形听觉实验室。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
LoopPlay/
├── README.md
├── PROMPT.md
├── web/       # 零构建纯离线 HTML/CSS/ES-Module JS（Canvas + Web Audio API）
├── presets/   # 通用示例预设 JSON（Buck、Boost、FSBB、Flyback、LLC 等）
└── tools/     # Python 独立数值校验脚本（核对误差 <0.1%）
```

## 快速启动

待 Claude 完成实现后在此补充双击打开方式与数值校验命令。
