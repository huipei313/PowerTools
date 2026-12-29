# PowerTools — 通用工程效率与互动工具套件

一套与具体项目解耦、零前端构建依赖（纯原生 HTML/CSS/JS + Python/C）、可离线复用的个人硬件与嵌入式通用工具集。

> 全局环境约束与架构规范见 [CLAUDE.md](CLAUDE.md)。本仓库独立于 `D:\01_学习与项目资料\`，不会修改原学习或固件目录中的任何文件。

## 子项目总览

| 子项目 | 定位 | 推荐运行方式 | 当前状态 |
|---|---|---|---|
| [VirtualPlant](VirtualPlant/README.md) | 通用嵌入式/电源虚拟靶机框架（VOFA+ / SCPI / WebSocket / 故障注入） | 单会话 Claude Code | 已完成（v0.1.0，124 项测试通过；全部为虚拟仿真） |
| [BOMGuard](BOMGuard/README.md) | 通用硬件原理图 & BOM 防呆体检器（`.epro2` / CSV / Excel / Diff） | 单会话 Claude Code | 已完成（182 项测试通过；`.epro2` 为实验性，未用真实工程验证） |
| [SpiceLab](SpiceLab/README.md) | 通用 LTspice 自动化扫参、蒙特卡洛、消融与 E24/E96 寻优器 | 单会话 Claude Code | 已完成（164 项测试通过；4 种模式均已用本机 LTspice 24.0.12 实跑） |
| [LoopPlay](LoopPlay/README.md) | 通用电力电子环路与波形交互游乐场（Bode / 闯关 / 听觉实验室） | 单会话 Claude Code | 已完成（36 项测试 + 20 项 Python 数值校验通过；未做硬件对比） |
| [DebugER](DebugER/README.md) | 数据驱动通用硬件 Debug 病例引擎（YAML 病例包 + 虚拟仪器破案） | 单会话 Claude Code | 已完成（67 项测试通过，6 个内置教学模拟病例） |
| [BenchLog](BenchLog/README.md) | 通用实验台测试记录与报告生成器（手机录入 / 归档 / 偏差图） | 单会话 Claude Code | 已完成（221 项测试通过；手机真机与 Tailscale 链路尚未实测） |
| [RadarFlow](RadarFlow/README.md) | 通用多 Agent 网页情报深挖与定时推送引擎（核验看板 / 每日雷达） | Claude Workflow / 单会话 | 已完成（130 项测试通过；合成数据验证，真实联网 Workflow 尚未实跑） |
| [PowerHub](PowerHub/README.md) | 统一子域名在线平台网关（单端口汇集全部 7 个工具，适配 Cloudflare Tunnel / Tailscale） | 本地服务 / Tunnel | 已完成（76 项测试通过，含本机浏览器和 LTspice 仿真，真实隧道与手机真机待联调） |

## 快速使用

每个子项目均自带 `README.md`、示例预设与自动化测试，彼此独立运行：

- **统一在线门户（推荐）**：进入 `PowerHub` 执行 `uv sync` 与 `uv run powerhub serve`，即可通过 `http://localhost:8000/` 及 `*.localhost:8000` 访问全部 7 个工具。
- **Python / CLI / 本地服务项目**（`VirtualPlant`、`BOMGuard`、`SpiceLab`、`BenchLog`、`RadarFlow`）：进入对应子目录执行 `uv sync` 后，按该目录 `README.md` 中的 `uv run ...` 命令启动或运行 `uv run pytest`。
- **纯离线前端项目**（`LoopPlay`、`DebugER`）：直接双击对应子目录下的 `web/index.html` 即可离线运行。

## 二次开发 / 扩展说明

在目标子目录（例如 `D:\PowerTools\VirtualPlant\`）打开 Claude Code，结合 `../CLAUDE.md` 与本目录 `PROMPT.md` / `README.md` 即可继续扩展新预设、新规则、新病例或新协议插件。

> 若使用 `RadarFlow` 并希望并发核查外部网页，可在 `D:\PowerTools\RadarFlow\` 中按 `workflows/README.md` 启动 Claude Workflow。

## 仓库环境概览

- Windows + PowerShell 5.1（不支持 `&&`）
- 已就绪：`git`、`python` (3.14)、`uv`、`gcc` (MinGW-w64 15.2)、`D:\LTspice\LTspice.exe`
- 无 `node` / `npm`：所有交互页面与报告均为零构建纯离线网页。
