# PowerTools — 通用工程效率与互动工具套件

一套与具体项目解耦、零前端构建依赖（纯原生 HTML/CSS/JS + Python/C）、可离线复用的个人硬件与嵌入式通用工具集。

> 全球环境约束与架构规范见 [CLAUDE.md](CLAUDE.md)。本仓库独立于 `D:\01_学习与项目资料\`，不会修改原学习或固件目录中的任何文件。

## 子项目总览

| 子项目 | 定位 | 推荐运行方式 | 当前状态 |
|---|---|---|---|
| [VirtualPlant](VirtualPlant/README.md) | 通用嵌入式/电源虚拟靶机框架（VOFA+ / SCPI / WebSocket / 故障注入） | 单会话 Claude Code | 待 Claude 构建 |
| [BOMGuard](BOMGuard/README.md) | 通用硬件原理图 & BOM 防呆体检器（`.epro2` / CSV / Excel / Diff） | 单会话 Claude Code | 待 Claude 构建 |
| [SpiceLab](SpiceLab/README.md) | 通用 LTspice 自动化扫参、蒙特卡洛、消融与 E24/E96 寻优器 | 单会话 Claude Code | 待 Claude 构建 |
| [LoopPlay](LoopPlay/README.md) | 通用电力电子环路与波形交互游乐场（Bode / 闯关 / 听觉实验室） | 单会话 Claude Code | 待 Claude 构建 |
| [DebugER](DebugER/README.md) | 数据驱动通用硬件 Debug 病例引擎（YAML 病例包 + 虚拟仪器破案） | 单会话 Claude Code | 待 Claude 构建 |
| [BenchLog](BenchLog/README.md) | 通用实验台测试记录与报告生成器（手机录入 / 归档 / 偏差图） | 单会话 Claude Code | 待 Claude 构建 |
| [RadarFlow](RadarFlow/README.md) | 通用多 Agent 网页情报深挖与定时推送引擎（核验看板 / 每日雷达） | Claude Workflow / 单会话 | 待 Claude 构建 |

## 一句话启动任意子项目

在目标子目录（例如 `D:\PowerTools\VirtualPlant\`）打开 Claude Code，直接输入：

```text
读取 ../CLAUDE.md 和本目录 PROMPT.md，按要求完成实现并通过全部自测。
```

> 若使用 `RadarFlow` 并希望并发核查外部网页，可在 `D:\PowerTools\RadarFlow\` 中按 `PROMPT.md` 启动 Claude Workflow。

## 仓库环境概览

- Windows + PowerShell 5.1（不支持 `&&`）
- 已就绪：`git`、`python` (3.14)、`uv`、`gcc` (MinGW-w64 15.2)、`D:\LTspice\LTspice.exe`
- 无 `node` / `npm`：所有交互页面与报告均为零构建纯离线网页。
