# PowerTools — Claude Code 全局开发规范

本仓库（`D:\PowerTools\`）是完全独立、通用化的个人工程效率与互动工具套件，与 `D:\01_学习与项目资料\` 彻底隔离。任何子项目会话启动时，请先阅读本文件与目标子目录下的 `PROMPT.md`。

## 1. 本机工具链与环境约束

- **操作系统**：Windows + PowerShell 5.1
  - PowerShell 5.1 **不支持 `&&` / `||` 命令链**，请用 `;` 并检查 `$LASTEXITCODE` 或 `$?`。
  - 运行当前目录下的可执行文件需加 `.\` 前缀。
- **已安装工具**：
  - `git`（`C:\Program Files\Git\cmd\git.exe`）
  - `python`（Python 3.14，`%LOCALAPPDATA%\Programs\Python\Python314\python.exe`）
  - `uv`（`%USERPROFILE%\.local\bin\uv.exe`）
  - `gcc`（MinGW-w64 15.2，`D:\x86_64-15.2.0-release-win32-seh-ucrt-rt_v13-rev1\mingw64\bin\gcc.exe`）
  - LTspice（`D:\LTspice\LTspice.exe`）
- **未安装 `node` / `npm`**：
  - **所有前端、报告、交互网页**（含 `VirtualPlant`、`BOMGuard`、`SpiceLab`、`LoopPlay`、`DebugER`、`BenchLog`、`RadarFlow` 看板）必须采用**零构建、纯离线可运行的原生 HTML / CSS / ES-Module JS + Canvas / SVG / Web Audio API**。
  - 禁止依赖 Vite / Webpack / npm / TypeScript 编译流程，也禁止引入必须联网才能加载的外部 CDN 资源（字体、图标、图表库均须本地原生实现或内联）。
  - 静态页面应可直接双击 `index.html` 打开，或由 Python 标准库 / 轻量本地 HTTP 服务托管。

## 2. 统一架构原则：三层解耦

所有工具必须做到**不局限于单一硬件项目**，严格遵循：

1. **核心引擎（Engine）**：通用算法、解析器、协议层、渲染器，**严禁把某块具体板卡或项目参数写死在引擎代码中**。
2. **声明式配置 / 插件（Config / Plugin）**：通过 `YAML` / `JSON` 或清晰定义的插件接口注入对象参数、规则、病例、测试计划或监控主题。
3. **示例预设（`presets/`、`examples/`、`cases/`、`topics/`）**：用通用示例证明引擎的可复用性；用户日后只需新增配置即可接入新项目。

## 3. 工程操作规范

### LTspice 批处理
- 调用方式：`D:\LTspice\LTspice.exe -b <file.cir>`，从同名 `.log` 提取 `.meas` 指标。
- 必须先把 `.cir`（及依赖模型）复制到 `$env:TEMP` 下的独立临时子目录运行，**提取完结果后自动清理 `.raw` / `.op.raw` / `.db` 等大文件**，不得污染仓库或源工程目录。
- 多个瞬态仿真（`.tran`）必须**顺序运行**，避免线程争抢；小信号交流仿真（`.ac`）可做受控并发。

### C/C++ 编译产物
- 临时测试可执行文件与动态库（`.exe` / `.dll` / `.o`）统一输出到 `$env:TEMP`（避免污染源码目录）。
- 若项目交付物确实需要本地编译运行，请在 `.gitignore` 覆盖的前提下提供一键构建脚本（PowerShell / Python）。

### Python 环境
- 优先使用 `uv` 管理虚拟环境与依赖（`uv sync` / `uv run pytest`），尽量控制第三方依赖精简（纯标准库能干净完成的地方不乱引重依赖）。
- 兼容 Python 3.11+（本机默认 3.14）。

## 4. 数据诚实与安全边界

- **严禁混淆数据来源**：所有文档、报告、图表与界面中必须明确标注“理论计算”“仿真结果”“MOCK 演示”或“硬件实测”，绝不把模拟/假数据写成真实实测。
- **隐私保护**：严禁在代码、注释、示例配置、测试夹具或文档中写入任何个人姓名、学校、电话、邮箱或真实身份信息。
- **凭据安全**：严禁硬编码或打印任何 API Key、Token、Webhook 地址或密码；需要外部推送时默认 `dry-run` 预览。
- **仓库隔离**：严禁修改、删除或覆盖 `D:\01_学习与项目资料\` 下的任何文件。
- **Git 操作边界**：只在本地提交，**不要添加或推送任何远端仓库**，除非用户明确要求。

## 5. 每个子项目的交付验收标准

完成一个子项目时，必须同时满足：

1. 代码完整可运行，符合本文件零构建与三层解耦约束；
2. 编写并跑通全部自动化测试（`pytest`、Python 数值校验、LTspice 实跑或病例校验等）；
3. 补齐子项目 `README.md`（实际目录结构、安装/运行命令、配置格式说明、示例演示方式）；
4. 将子项目 `README.md` 及根 `D:\PowerTools\README.md` 总览表中对应项目的状态从“待 Claude 构建”更新为实际完成状态；
5. 在最终回复中列出新增/修改的文件、实际运行的验证命令与结果、以及仍未验证的边界项。
