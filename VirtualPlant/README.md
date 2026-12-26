# VirtualPlant

通用嵌入式与电力电子「虚拟靶机（Digital Twin）」框架：将物理被控对象（Plant 插件 / YAML 预设）、故障注入引擎、通信协议（VOFA+ / 可配置 SCPI / WebSocket JSON-RPC）与零构建浏览器示波器控制台彻底解耦。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
VirtualPlant/
├── pyproject.toml
├── README.md
├── PROMPT.md
├── src/virtualplant/   # 核心引擎、插件接口、故障注入与协议服务
├── presets/            # 跨领域示例预设（同步 Buck、二阶 RLC/电机 PID、四开关 Buck-Boost 模板）
├── web/                # 零构建纯离线原生 HTML/CSS/JS 多通道示波器控制台
└── tests/              # 自动化单元测试与协议集成测试
```

## 快速启动

待 Claude 完成实现后在此补充真实安装、启动及 Tailscale 远程接入命令。
