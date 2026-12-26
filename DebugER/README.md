# DebugER

数据驱动的通用「硬件 Debug 交互推理游戏引擎」：将通用电路渲染/测量引擎与声明式 YAML 病例包彻底分离，内置万用表、示波器（含长地线夹/短地弹簧及热地短路安全检测）、红外热像仪与可调限流源。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
DebugER/
├── README.md
├── PROMPT.md
├── web/      # 零构建纯离线 HTML/SVG/Canvas 通用交互推理引擎
├── cases/    # 声明式 YAML 病例包与 Schema 说明
└── tools/    # cases/*.yaml 语法/完整性校验脚本与前端数据打包器（如需要）
```

## 快速启动

待 Claude 完成实现后在此补充病例校验命令与离线游玩方式。
