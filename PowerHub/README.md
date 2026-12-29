# PowerHub — PowerTools 统一子域名在线平台

在不改动原有 7 个子项目源码、零 Node/npm 构建、零外部 CDN 的前提下，通过单个本地端口（默认 `127.0.0.1:8000`）按 `Host` 子域名把全部 7 个工具汇总成可直接通过 **Cloudflare Tunnel + Cloudflare Access** 或 **Tailscale** 远程访问的在线 Web 平台。

## 架构概览

```text
浏览器 / 手机
   │  HTTPS（Cloudflare Tunnel + Access 或 Tailscale）
   ▼
PowerHub 网关（aiohttp，单端口 127.0.0.1:8000）
   ├─ tools.你的域名   → 统一门户（状态汇总 + 子域名快捷入口）
   ├─ loop.你的域名    → LoopPlay（直出 LoopPlay/web/）
   ├─ debug.你的域名   → DebugER（直出 DebugER/web/）
   ├─ bom.你的域名     → BOMGuard（在线上传 Check/Diff + 报告归档）
   ├─ bench.你的域名   → BenchLog（内嵌 BenchServer，反向代理并保留 Host/Origin）
   ├─ plant.你的域名   → VirtualPlant（内嵌 App，反向代理 HTTP + /ws 二进制波形帧）
   ├─ radar.你的域名   → RadarFlow（看板中心 + 上传主题/JSON 在线渲染）
   └─ spice.你的域名   → SpiceLab（报告中心 + LTspice 串行排队运行）
```

> 数据诚实原则：所有子项目原有的“静态解析 / 理论计算 / 虚拟仿真 / MOCK 演示 / LTspice 仿真”标注全部完整保留。  
> 安全边界：PowerHub 本身不内置账号密码，鉴权交给 **Cloudflare Access** 或 **Tailscale** 网络层。

## 目录结构

```text
PowerHub/
├─ config/
│  ├─ powerhub.yaml           # 监听地址、主域名、子域名映射与各子项目路径
│  └─ virtualplant_web.yaml   # 内嵌 VirtualPlant 专用（仅 web + recorder，避免端口冲突）
├─ src/powerhub/
│  ├─ config.py               # 配置加载与环境变量/CLI 覆盖
│  ├─ archive.py              # 目录范围校验、报告暂存与版本切换
│  ├─ http_util.py            # 请求校验、分块上传与报告安全策略
│  ├─ router.py               # Host 子域名路由器与动态链接生成
│  ├─ proxy.py                # 保留 Host/Origin 的 HTTP 与 WebSocket 反向代理
│  ├─ portal.py               # 统一门户页面与 /api/status 状态聚合
│  ├─ server.py               # aiohttp 网关服务与生命周期管理
│  ├─ cli.py                  # powerhub serve / check / routes
│  └─ services/               # 七大子项目服务适配层
├─ web/                       # 原生 HTML/CSS/JS（自适应桌面与手机，支持暗色模式）
├─ deploy/                    # cloudflared / Caddy / PowerShell 启动模板
├─ tests/                     # 网关、上游集成、浏览器与本机 LTspice 回归
└─ AUDIT.md                   # 五轮排查记录、复现步骤、测试结果和验证范围
```

## 快速启动（本地 `*.localhost:8000`）

现代浏览器（Chrome / Edge / Firefox）原生将 `*.localhost` 解析到 `127.0.0.1`，无需修改 `hosts` 文件：

```powershell
cd D:\PowerTools\PowerHub
uv sync
uv run powerhub check
uv run powerhub serve
```

按 Ctrl+C、Ctrl+Break 或直接关闭窗口都会正常停服，并清理临时目录。需要保存日志时可重定向输出：

```powershell
.\deploy\start_powerhub.ps1 *> "$env:TEMP\powerhub.log"
```

启动后可直接打开：

- 统一门户：`http://localhost:8000/`
- LoopPlay：`http://loop.localhost:8000/`
- DebugER：`http://debug.localhost:8000/`
- BOMGuard：`http://bom.localhost:8000/`
- BenchLog：`http://bench.localhost:8000/`
- VirtualPlant：`http://plant.localhost:8000/`
- RadarFlow：`http://radar.localhost:8000/`
- SpiceLab：`http://spice.localhost:8000/`

### 本地演示

- 打开 BOMGuard，点击“一键运行 MOCK 演示”，分别查看静态检查和改版对比报告。自选文件支持 `.csv`、`.tsv`、`.xlsx`、`.epro2`，多板工程可填写板卡名。选好文件后又修改过，需要重新选择再提交。未上传规则时使用 `bomguard.default_rules`。
- 打开 RadarFlow，点击“渲染示例主题”，可查看实体核验与每日雷达两套 MOCK 看板。演示使用示例配套的固定时间和历史记录。上传自己的主题时提供一个 YAML、至少一个输入 JSON 和可选的一份历史 JSON。服务仅生成推送预览文件。
- 打开 SpiceLab，先点“校验配置”。要生成仿真结果，需本机安装 LTspice 并允许在线运行。选择 `filter_ac` 的 `grid` 可运行交流扫参。运行结果属于仿真数据，不能作为硬件实测。

## 远程访问配置

### 方案 A：Cloudflare Tunnel + Cloudflare Access（推荐）

1. 使用 `uv run powerhub routes --domain example.com` 核对入口。默认生成 18 个主机名和一条 404 兜底规则。[cloudflared 示例](deploy/cloudflared-config.example.yml) 只列出门户的 3 个别名和 7 个工具的主入口。仅发布实际使用的域名，保留兜底规则。
2. 在 Cloudflare Zero Trust 为每个公开入口配置 Access 策略。若发布根域名 `example.com`，需单独保护它，`*.example.com` 仅覆盖子域名。核对所有别名的 DNS、隧道和鉴权范围。
3. 保持监听 `127.0.0.1:8000`，将示例中的域名换成自己的主域名。

```powershell
cd D:\PowerTools\PowerHub
.\deploy\start_powerhub.ps1 -Domain example.com
```

反向代理应保留外部 `Host` 和 `Origin`，覆盖客户端传来的 `X-Forwarded-Proto`。PowerHub 仅在对端是 `127.0.0.1` 或 `::1` 且只有一个该请求头时采信它。入口没有显式端口且转发协议为 HTTPS 时，门户链接不带内部端口。BenchLog 与 VirtualPlant 的 `allowed_hosts` 随配置域名更新。

### 方案 B：Tailscale 组网访问

- **仅打开门户**　用 `serve --host` 绑定本机 Tailscale 地址，在受控网络中通过该 IP 和端口访问。IP、`*.ts.net` 和未配置的单标签主机名只进入门户。手机上的 `localhost` 指向手机本身，无法通过该名称访问电脑上的工具。
- **访问各工具**　把 `tools.example.com` 和 `*.tools.example.com` 解析到本机 Tailscale IP，配合 [Caddy 示例](deploy/Caddyfile.example) 反代到 `127.0.0.1:8000`，以 `--domain tools.example.com` 启动。请限制反代入口的网络访问范围，并配置域名证书。

## 配置说明（`config/powerhub.yaml`）

配置使用 UTF-8 YAML。相对路径以所选配置文件所在目录为基准。`--config` 可指定另一份配置。

| 配置项 | 生效方式 |
|---|---|
| `server.host`、`port`、`base_domain` | 命令行优先于 `POWERHUB_HOST`、`POWERHUB_PORT`、`POWERHUB_DOMAIN`，再使用 YAML。`--host` 和 `--port` 仅用于 `serve`，`--domain` 适用于全部命令。 |
| `server.extra_domains`、`subdomains` | `--extra-domain` 可重复，追加到域名列表。主域名使用 DNS 名，子域名列表中首项用于生成链接，仅门户允许空标签。`localhost` 始终保留。`routes` 会列出主域名和全部额外域名。 |
| `server.public_scheme` | 仅在 YAML 配置。空字符串表示自动判断。固定 `https` 或 `http` 将覆盖代理头，并用于所有入口的同源校验。本机 HTTP 和外部 HTTPS 并用时留空。 |
| `benchlog.plan`、`workspace` | 默认读取 `BenchLog/examples/buck_demo/test_plan.yaml`，归档到 `PowerHub/data/benchlog`。请将 MOCK 演示和硬件实测分开归档。 |
| `virtualplant.enable_extra_protocols` | 默认 `false`，使用 Web 和调参记录器。启用后读取 `server_config`。 |
| `spicelab.allow_run`、`ltspice` | 默认允许运行，仿真任务串行出队。仅浏览历史报告时设 `allow_run: false`。`ltspice` 留空时自动查找，可指定程序路径。 |
| `radarflow.output_dirs`、`spicelab.output_dirs` | 浏览目录按路径去重，并纳入 `render_out_dir` 或 `run_out_dir`。界面用编号区分同名来源。 |

### 归档与版本

默认在线输出保存在已忽略的 `PowerHub/data/`。BOMGuard 每次提交都有独立报告编号。RadarFlow 同一主题或 SpiceLab 同一实验和模式再次生成时，PowerHub 先写完全部文件，再切换 `.powerhub-current` 指向 `.powerhub-versions/<版本号>/` 中的新版本。发布失败时原报告仍可读。

实验和报告目录可以使用中文、空格等合法的 Windows 名称，以点开头的目录不会列出。新报告被其他程序短暂占用时，发布最多重试 5 秒，仍失败才报错。

请从工作台、`/view/` 链接或 SpiceLab 离线索引打开最新报告。首次生成的顶层文件会保留，直接双击它可能看到旧版。旧版本不会自动删除，可用 `powerhub check` 查看各工具的占用、旧版本数量和异常退出留下的临时目录，再自行决定是否删除。备份时请包含版本目录与指针文件，避免把同一输出目录配置给其他写入程序。

## 常用命令与测试

```powershell
cd D:\PowerTools\PowerHub
uv run powerhub check                       # 校验路径和配置文件，检测 LTspice，列出归档占用和残留
uv run powerhub routes --domain example.com # 导出子域名路由表与 Tunnel ingress
uv run pytest                               # 运行全量自动化测试
```

本机 Windows PowerShell 5.1 下 76 项测试全部通过（Python 3.14.3 和 3.12.10，上一版本另在 3.11 和 3.13 上通过），包含报告版本切换并发、文件占用、关闭窗口和页面出错提示的回归。测试使用临时工作区和回环服务。`tests/test_browser.py` 调用本机 Chrome、Edge 或 Chromium，包含 375 像素宽的页面检查和两种颜色模式的文字对比度检查。`tests/test_integration.py` 在 Windows 上检查电源策略，并用 LTspice 完成两点交流仿真和一次瞬态作业中止。缺少浏览器、适用平台或 LTspice 时，对应测试会跳过。外部隧道和真机验证范围见 [审计记录](AUDIT.md)。

## 安全与边界说明

- **来源校验**　网关校验写操作和 WebSocket 握手的浏览器来源。携带跨站标记或 Origin 的协议、主机、端口与入口不符时返回 403。没有这类来源头的命令行客户端仍可访问，必须另设网络鉴权。
- **报告隔离**　通过 PowerHub 打开的 BOMGuard 和 SpiceLab 报告使用沙箱。RadarFlow 为保留“已跟进”状态使用同源存储。三者都只允许与本机安装的模板哈希匹配的脚本，禁止脚本网络连接和表单提交。旧报告若使用不同脚本，交互可能不可用，需用当前模板重新生成。直接从磁盘打开时不附加网关响应头。
- **上传**　网关默认限 90 MiB，BenchLog 入口按上游限 80 MiB。已知长度的代理请求直接转发，无长度的先分块写入临时文件。BOMGuard 与 RadarFlow 表单最多 200 项，文件共享总量上限，单个文本项最多 64 KiB。超出大小限额返回 413，压缩请求体返回 415。大文件仍需要临时磁盘空间和上游解析内存。
- **仿真队列**　最多等待 20 个任务，相同实验和模式在排队或运行时复用原任务。内存保留最近 30 条已结束记录，停止服务时取消等待项并终止当前作业的 LTspice 子进程。
- **配置校验**　重复键、未知配置项、错误类型的端口和带引号的布尔开关（如 `allow_run: "false"`）会报错。
- **切勿在无外部鉴权时暴露到公网**：请仅监听 `127.0.0.1` 经 Cloudflare Tunnel + Access 暴露，或仅在 Tailscale 内网访问。
- **多用户隔离**：`VirtualPlant` 内嵌的是单实例仿真引擎（与原版一致），适合个人或小团队协同查看同一靶机；如需每人独立仿真实例，应为不同用户单独部署进程或容器。
- **LTspice 安全边界**：`SpiceLab` 在线运行只允许启动 `experiments_dir` 下已预先配置的 `experiment.yaml`，不接受任意上传的 `.cir` 网表，避免任意命令或网表执行风险。
