# PowerHub 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：通读全部源码、页面、配置、模板与测试，再用最小脚本实跑复现（含真实 LTspice 与无头 Chrome）
> 第 2、3 节记录首轮修复前的位置，第 6 至 9 节分别记录第二至五轮的问题位置和修复位置。行号以各轮快照为准，当前代码以第 9 节为准。

**五轮累计确认 49 条，均已修复并通过对应的本地回归。** 第五轮检查页面出错提示、深色模式和边界输入，新增 5 条 P2。第四轮补测持续负载、异常结束和 Python 版本，新增 2 条 P2。第三轮新增 5 条，没有新的 P0，最优先的是新报告被短暂占用时丢失结果，以及中文目录被静默隐藏。前两轮最优先处理的是写操作来源校验、报告脚本隔离，以及 Windows 目录联接导致的索引与写入越界，最后一项依赖已有本机目录布局。实际外部部署范围见第 10 节。

| 范围 | P0 | P1 | P2 | 合计 |
|---|---:|---:|---:|---:|
| 第一轮 | 2 | 15 | 13 | 30 |
| 第二轮新增 | 1 | 5 | 1 | 7 |
| 第三轮新增 | 0 | 2 | 3 | 5 |
| 第四轮新增 | 0 | 0 | 2 | 2 |
| 第五轮新增 | 0 | 0 | 5 | 5 |
| 五轮累计 | **3** | **22** | **24** | **49** |

## 1. 当前工作区快照

- **Git**：分支 `main`，最新提交 `d9d553d`；`PowerHub/` 整个目录尚未跟踪（`?? PowerHub/`）。
- **环境**：Windows 11、PowerShell 5.1、Python 3.14.3、aiohttp 3.14.5、websockets 17.4，本机已装 LTspice。
- **修复前实跑（PowerShell 5.1）**：

| 命令 | 结果 | 退出码 |
|---|---|---:|
| `uv run pytest -v` | 12 passed（2.88s） | 0 |
| `uv run powerhub check` | 7 个子项目均“就绪”，检测到 LTspice | 0 |
| `uv run powerhub routes --domain example.com` | 输出 8 行路由、18 条主机名规则及 1 条 404 兜底规则 | 0 |

- **第一轮结果（2026-12-27）**　30 条已修复，`uv run pytest -q` 为 37 passed（26.65 秒，2 条 aiohttp 弃用警告），`check` 与 `routes` 退出码均为 0。3 条浏览器相关回归仍待补齐，第二轮结果见第 6 节。

## 2. 第一轮问题总览

第一轮 **P0 × 2、P1 × 15、P2 × 13**。统计按独立根因去重，第二轮新增条目另列在第 6 节。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `PHB-P0-01` | P0 | 已修复 | `server.py#L97-L133` | 自有 POST 接口不校验来源，任意网页可触发 LTspice 运行和写盘 |
| `PHB-P0-02` | P0 | 已修复 | `spicelab_svc.py#L354-L361`、`bomguard_svc.py#L33-L36`、`radarflow_svc.py#L201-L208` | 同源报告没有隔离，报告内脚本可调用 `/api/*` |
| `PHB-P1-01` | P1 | 已修复 | `bomguard_svc.py#L259-L272`、`radarflow_svc.py#L214-L227` | 上传总量没有上限，全部读入内存 |
| `PHB-P1-02` | P1 | 已修复 | `spicelab_svc.py#L77-L78,L317-L329` | 仿真队列与 `_jobs` 无上限、不去重 |
| `PHB-P1-03` | P1 | 已修复 | `spicelab_svc.py#L45,L86-L94` | 停服后 LTspice 继续跑，进程迟迟不退出 |
| `PHB-P1-04` | P1 | 已修复 | `server.py#L78-L95`、`proxy.py#L103-L178` | 只要开着 VirtualPlant 页面，停服要等约 120 秒 |
| `PHB-P1-05` | P1 | 已修复 | `proxy.py#L10-L22,L70` | 转发 `Expect: 100-continue`，请求挂起直至超时 |
| `PHB-P1-06` | P1 | 已修复 | `proxy.py#L86-L100` | 上游中途断开时，把第二份响应写进正文且连接不关闭 |
| `PHB-P1-07` | P1 | 已修复 | `spicelab_svc.py#L176-L192`、`radarflow_svc.py#L127-L139`、`server.py#L53-L62` | 一个异常结果文件让列表和整个门户返回 500 |
| `PHB-P1-08` | P1 | 已修复 | `radarflow_svc.py#L161-L166`、`spicelab_svc.py#L197-L202` | 输出目录不在 `output_dirs` 时索引错位，报告 404 |
| `PHB-P1-09` | P1 | 已修复 | `radarflow_svc.py#L69-L72` | 并发渲染同一主题会读到半截文件 |
| `PHB-P1-10` | P1 | 已修复 | `virtualplant_svc.py#L35-L66` | 没有关闭 Windows 后台限速（EcoQoS） |
| `PHB-P1-11` | P1 | 已修复 | `server.py#L53-L62`、`portal.py#L83`、`spicelab_svc.py#L102-L195` | 状态统计在事件循环里读盘，会卡住仿真 |
| `PHB-P1-12` | P1 | 已修复 | `bomguard_svc.py#L259-L291`、`radarflow_svc.py#L210-L267`、`spicelab_svc.py#L275-L303` | 畸形请求和特殊文件名返回非 JSON 的 500 |
| `PHB-P1-13` | P1 | 已修复 | `config.py#L159-L165,L312` | `allow_run: "false"` 或键名写错时仍允许运行 |
| `PHB-P1-14` | P1 | 已修复 | `proxy.py#L122-L167` | WebSocket 关闭码丢失；失联客户端的会话不释放 |
| `PHB-P1-15` | P1 | 已修复 | `proxy.py#L71-L74` | 代理把整个上传缓存在网关内存 |
| `PHB-P2-01` | P2 | 已修复 | `config.py#L283`、`bomguard_svc.py#L65,L131` | `bomguard.default_rules` 从未使用 |
| `PHB-P2-02` | P2 | 已修复 | `cli.py#L79` | 全新克隆时 `check` 误报 RadarFlow 缺失并返回 1 |
| `PHB-P2-03` | P2 | 已修复 | `cli.py#L100-L102,L143` | 端口被占用时抛出 traceback |
| `PHB-P2-04` | P2 | 已修复 | `deploy/start_powerhub.ps1#L1-L17` | 启动脚本总是覆盖配置和环境变量；逗号分隔的域名失效 |
| `PHB-P2-05` | P2 | 已修复 | `deploy/Caddyfile.example#L5-L16` | 域名与 README 方案 B 不一致，全部落到门户；改写 Host 会丢端口 |
| `PHB-P2-06` | P2 | 已修复 | `router.py#L35-L43` | `public_scheme` 会被请求头覆盖 |
| `PHB-P2-07` | P2 | 已修复 | `services/__init__.py#L75-L79`、`benchlog_svc.py#L97` | `/api/status` 和错误信息泄露本机绝对路径 |
| `PHB-P2-08` | P2 | 已修复 | `web/spicelab.js#L20-L41,L133-L146` | 轮询遇到一次网络错误就永久停止；连点重复入队 |
| `PHB-P2-09` | P2 | 已修复 | `radarflow_svc.py#L142`、`web/spicelab.js#L95-L108`、`web/bomguard.html#L61-L81` | 同名目录无法区分；Diff 表单缺板卡名 |
| `PHB-P2-10` | P2 | 已修复 | `spicelab_svc.py#L234`、`benchlog_svc.py#L86-L88`、`bomguard_svc.py#L221` | 失败或读取异常被显示成正常结果 |
| `PHB-P2-11` | P2 | 已修复 | `radarflow_svc.py#L48,L269-L298` | 示例雷达按当前时间过滤，只剩 1 张卡片 |
| `PHB-P2-12` | P2 | 已修复 | `portal.py#L108`、`proxy.py#L130-L131`、`router.py#L11-L22` | HEAD 返回 404、握手 403 变 502、畸形 Host 被接受 |
| `PHB-P2-13` | P2 | 已修复 | `tests/`、`README.md` | 测试盲区较大，文档缺少相关说明 |

表中未写目录的 `.py` 文件均位于 `src/powerhub/` 或 `src/powerhub/services/`。

## 3. 问题详情

### PHB-P0-01：自有 POST 接口没有跨站来源校验
- **地址**：`src/powerhub/server.py#L97-L133`（分发处没有校验）；受影响：`spicelab_svc.py#L267`、`bomguard_svc.py#L231-L236`、`radarflow_svc.py#L176-L179`
- **根因**　BenchLog 与 VirtualPlant 自带来源校验，PowerHub 的三个工作台未校验来源。服务端允许处理来自跨站请求的写操作。外层认证和浏览器 Cookie 的实际行为取决于部署配置，本轮未连接 Cloudflare Access。
- **复现**　本机回环请求提供跨站来源标记，`bom` 与 `radar` 的 `/api/demo` 均返回 201。`spice` 接口的 500 次提交为隔离队列测试，全部 202，与下文 `PHB-P1-02` 是同一组记录，没有执行 500 次 LTspice。
- **修复方向**：在 `_dispatch` 对所有非只读方法统一校验：`Origin` 的主机必须等于 `Host`，`Sec-Fetch-Site` 不能是 `cross-site` / `same-site`。没有这两个头的命令行请求照常放行，与 BenchLog 一致。
- **回归测试点**：跨站、兄弟子域名、`Origin: null` 均 403；同源、HTTPS 隧道、无 Origin 均通过。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P0-02：同源报告缺少隔离（对应 `BLG-P0-01`）
- **地址**：`spicelab_svc.py#L354-L361`（无 CSP）、`bomguard_svc.py#L33-L36`（`script-src 'unsafe-inline'`）、`radarflow_svc.py#L201-L208`（只依赖文件内的 `<meta>`）；四个自有页面也没有 CSP
- **根因**：报告与 `/api/*` 同源。BOMGuard 的 `default-src 'none'` 能挡住直接 `fetch`，但脚本可以打开同源的 `/`，再借那个没有 CSP 的窗口发请求。
- **复现**（无头 Chrome，在报告目录放入含脚本的 HTML；为便于自动化关闭了弹窗拦截）：
  - SpiceLab：`fetch('/api/run')` 返回 202，任务入队。
  - BOMGuard：直接 `fetch` 被拦，但 `open('/')` 后调用 `w.fetch('/api/demo')` 返回 201，生成了 2 份报告。
- **定级依据**　按 `BLG-P0-01` 的隔离要求列为 P0，依据是同源报告可以触发写操作。复现需要预先放入含脚本的报告，未证明正常上传能注入脚本。
- **修复方向**：BOMGuard、SpiceLab 报告加响应头 `sandbox allow-scripts`（不带 `allow-same-origin`）；RadarFlow 看板要用 `localStorage`，不能进沙箱，改为响应头只放行自带脚本的哈希；自有页面用 `script-src 'self'` 与 `frame-ancestors 'none'`；JSON、CSV、Markdown 禁止脚本。
- **回归测试点**：各类响应的 CSP；真实浏览器中恶意报告无法调用接口，正常报告仍可交互。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-01：BOMGuard / RadarFlow 上传总量没有上限
- **地址**：`bomguard_svc.py#L259-L272`、`radarflow_svc.py#L214-L227`
- **根因**：`client_max_size` 对 multipart 只限制单个分段，不限制总量；代码把每个分段都读进内存。`pyproject.toml` 允许的 aiohttp 3.10 是否连单段都不限制，本次没有验证。
- **复现**：上限设为 1 MB，单段 5 MB 返回 413；8 段各 0.9 MB（共 7.2 MB）全部读完。
- **修复方向**：先看 `Content-Length`，再在分块读取时累计总量，并限制分段数量，超限返回 413 JSON。
- **回归测试点**：单段超限、多段累计超限、chunked 无长度超限。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-02：仿真队列与任务列表无界
- **地址**：`spicelab_svc.py#L77-L78,L317-L329`
- **根因**：`asyncio.Queue()` 无上限；`_jobs` 只增不减，接口只展示最近 30 条；同一实验和模式可重复排队，后一次覆盖前一次报告。
- **复现**：连续提交 500 次全部 202，`len(_jobs) == 500`。
- **修复方向**：相同实验和模式仍在排队或运行时返回原任务；等待数设上限，超出返回 429；只保留最近若干条已结束任务。
- **回归测试点**：重复提交返回同一任务 id；队列满返回 429；历史被裁剪且未完成任务不丢。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-03：停服不会终止正在运行的 LTspice
- **地址**：`spicelab_svc.py#L45,L86-L94`
- **根因**：`stop()` 只取消协程，`asyncio.to_thread` 的线程不受影响；`LTspiceExecutor.stop` 事件从未设置。
- **复现**（真实 LTspice，`buck_tran` 的 `grid`）：`hub.stop()` 0.0 秒返回，任务仍为 `running`；此后 10 秒内每次采样都有 LTspice 进程，线程池又过 28.2 秒才结束，Ctrl+C 需要等这么久。
- **修复方向**：停服时设置取消标志，让执行器杀掉当前子进程并放弃剩余点；等线程结束后再返回，未完成任务标为“已取消”。
- **回归测试点**：运行中停服应数秒内返回，子进程已退出，排队任务不再启动。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-04：存在 WebSocket 连接时停服约 120 秒
- **地址**：`server.py#L78-L95`、`proxy.py#L103-L178`
- **根因**：aiohttp 清理时先等待所有处理函数结束（默认每阶段 60 秒），而 WebSocket 代理会一直运行；上游 VirtualPlant 要在这之后的 `on_cleanup` 才停止。
- **复现**：保持 1 个 `/ws` 连接，`hub.stop()` 用时 **121.7 秒**。
- **修复方向**：在 `on_shutdown` 主动关闭全部代理中的 WebSocket（关闭码 1001），并缩短 `shutdown_timeout`。
- **回归测试点**：有连接时停服在数秒内完成，客户端收到 1001。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-05：`Expect: 100-continue` 导致请求挂起
- **地址**：`proxy.py#L10-L22,L70`
- **根因**：网关已经回复 `100 Continue`，却又把 `Expect` 转发给上游。BenchLog 是 HTTP/1.0 服务，不会回复 100，aiohttp 客户端一直等到 120 秒超时。curl 上传较大文件时会自动带这个头。
- **复现**：向 `bench` 的 `/api/preview` 发送带 `Expect` 的请求，15 秒内只收到 `HTTP/1.1 100 Continue`。
- **修复方向**：`Expect` 由网关处理，不再转发。
- **回归测试点**：带 `Expect` 的请求立即得到 200。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-06：上游中途断开时响应损坏
- **地址**：`proxy.py#L86-L100`
- **根因**：响应头已发出后仍 `return web.json_response(502)`，第二份响应头和 JSON 被写进正文，客户端还在等剩余字节。
- **复现**：上游声明 100000 字节、只发 1000 字节后断开。客户端收到的流中有 2 个 `HTTP/1.1` 状态行，连接不关闭。
- **修复方向**：响应开始后出错就直接断开连接，让客户端识别为传输失败。
- **回归测试点**：流中只有一个状态行，连接被关闭。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-07：一个异常结果文件让门户整体不可用
- **地址**：`spicelab_svc.py#L176-L192`、`radarflow_svc.py#L127-L139`、`server.py#L53-L62`
- **根因**：只捕获 `OSError` / `ValueError`，合法 JSON 但结构不符时抛 `AttributeError` / `TypeError`；门户汇总时各服务之间没有隔离。
- **复现**：`results.json` 写 `[]`，或 `result.json` 写 `{"topic": null}`，对应列表接口和门户 `/api/status` 均 500。
- **修复方向**：逐项校验类型，坏文件只影响自身条目；门户逐个服务捕获异常并显示“未就绪”。
- **回归测试点**：多种畸形 JSON 下列表与门户均为 200；某个服务抛异常时其余服务正常。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-08：输出目录未列入 `output_dirs` 时链接错位
- **地址**：`radarflow_svc.py#L161-L166`、`spicelab_svc.py#L197-L202`
- **根因**：找不到匹配目录时返回最后一个索引，指向无关目录。
- **复现**：`output_dirs=(a, b)`、`render_out_dir=c`，示例渲染返回 `/view/1/...`，打开 404，列表也是空的。
- **修复方向**：服务启动时去重，并自动把输出目录并入浏览列表。
- **回归测试点**：未列入与重复列入两种配置下，返回的链接都能打开。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-09：并发渲染同一主题会读到半截文件
- **地址**：`radarflow_svc.py#L69-L72`
- **根因**：直接 `write_text` 覆盖目标文件，渲染之间也没有互斥。
- **复现**：2 个线程写、1 个线程读，62 次读取中 42 次拿到不完整的 `dashboard.html`。
- **修复方向**　串行渲染，先在同一卷写完整套文件，再切换版本。第二轮对 Windows 指针读取和替换加互斥保护，细节见第 6 节。
- **回归测试点**：并发读写时每次读到的都是完整文件，且不残留临时文件。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-10：VirtualPlant 缺少后台限速处理
- **地址**：`virtualplant_svc.py#L35-L66`
- **根因**：`_disable_power_throttling()` 只在原 `virtualplant/cli.py#L177-L178` 的 `serve` 中调用，内嵌时被跳过。
- **复现**：用 `GetProcessInformation` 查询，PowerHub 启动后 `ControlMask=0`（由系统决定）；调用原函数后为 `ControlMask=1, StateMask=0`（明确关闭限速）。实际掉速幅度取决于系统调度，本次没有测量。
- **修复方向**：启动 VirtualPlant 前调用同一函数。
- **回归测试点**：启动后查询进程状态（仅 Windows）。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-11：状态统计阻塞事件循环
- **地址**：`server.py#L53-L62`、`portal.py#L83`、`spicelab_svc.py#L102-L195`、`radarflow_svc.py#L102-L159`、`bomguard_svc.py#L201-L221`、`benchlog_svc.py#L83`
- **根因**：VirtualPlant 仿真与网关共用一个事件循环（10 ms 节拍），而门户状态、报告列表、实验发现都在循环里同步读盘和解析。
- **复现**：现有 5 份报告时一次统计 17 ms；增加到 105 份后首次 1879 ms，之后请求期间循环最长停顿 107 ms。
- **修复方向**：读盘和解析移到线程，循环内只保留 VirtualPlant 的内存状态。
- **回归测试点**：人为放慢读盘时，事件循环仍能按时响应。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-12：畸形请求与特殊文件名返回非 JSON 的 500
- **地址**：`bomguard_svc.py#L259-L291`、`radarflow_svc.py#L210-L267`、`spicelab_svc.py#L275-L303`
- **根因**：只捕获业务异常；用户文件名直接拼进临时路径；请求体没有校验是否为 JSON 对象。
- **复现**（均为 500 `text/plain`，前端只能显示 JSON 解析错误）：
  - multipart 边界缺失或内容损坏；文本字段不是 UTF-8；
  - 文件名 300 个字符；
  - RadarFlow 历史文件名为 `inputs`，与临时子目录重名；若与主题文件同名，则**覆盖主题文件**并报出误导性的 400；
  - SpiceLab 的请求体为 `[]`、`null` 或深层嵌套数组。
- **修复方向**　各上传项使用不同的临时子目录，校验扩展名后使用清理过的文件名。畸形输入返回 400，未预期异常统一转为 JSON 500 并在终端记录。
- **回归测试点**　格式无效的请求返回 4xx JSON。超长名、设备名和同名文件经安全处理后，内容有效的上传仍能返回 201，见 `tests/test_regressions.py#L366-L394`。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-13：安全开关写错时按“允许”处理
- **地址**：`config.py#L159-L165,L272-L312`
- **根因**：`bool("false")` 为 `True`；未知键被忽略，写错键名时退回默认值 `True`。
- **复现**：`allow_run: "false"` 与 `allow_runs: false` 加载后 `allow_run` 均为 `True`。
- **修复方向**：布尔项只接受 `true` / `false`；未知键直接报错，与其他子项目一致。
- **回归测试点**：上述两种配置报错，且错误信息指出键名。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-14：WebSocket 关闭码丢失，失联会话不释放
- **地址**：`proxy.py#L122-L167`
- **根因**：aiohttp 的 `async for` 遇到关闭帧直接结束循环，`CLOSE` 分支永远不会执行；两侧都没有心跳，而网关会替失联的浏览器应答上游的 ping。
- **复现**：发送 300 KB 消息，直连关闭码为 1009，经代理变成 1000。客户端只连接、不再收发，50 秒后会话仍在；直连时上游约 40 秒会清理。
- **修复方向**：循环结束后转发对端关闭码；对浏览器侧启用心跳。
- **回归测试点**：关闭码 1009 原样到达；失联客户端在心跳超时后释放。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-15：代理整包缓存上传内容
- **地址**：`proxy.py#L71-L74`
- **根因**：`await request.read()` 读完才转发，每个 80 MB 上传在网关多占一份内存，并发时叠加。超过 90 MB 时返回纯文本 413，录入页无法解析。
- **复现**：上传 79 MB，网关单次缓存 82,837,504 字节；95 MB 返回 413 `text/plain`。
- **修复方向**：已知长度时边收边转发；没有长度时有上限地读取（BenchLog 要求 `Content-Length`）；超限返回 413 JSON；超时改为按无数据时间计算，避免手机慢速上传被 120 秒总时限截断。
- **回归测试点**：大请求不再调用 `request.read()`，上游收到的内容一致，超限为 JSON。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-01：`bomguard.default_rules` 未生效
- **地址**：`config.py#L283`、`bomguard_svc.py#L65,L131`
- **根因与复现**：该值只被读取，从未传给 `load_rules()`。配置一份非法规则文件，示例检查仍返回 201。
- **修复方向**：用户未上传规则时使用该文件，并在报告中写明来源。
- **回归测试点**：自定义规则生效；非法规则报错。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-02：全新克隆时 `check` 误报缺失
- **地址**：`cli.py#L79`
- **根因与复现**：用 `out/` 是否存在判断 RadarFlow，而 `out/` 不入库。两个输出目录都不存在时退出码为 1，服务其实可用。
- **修复方向**：改查主题与示例目录。
- **回归测试点**：输出目录不存在时退出码为 0；主题目录缺失时为 1。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-03：端口被占用时抛出 traceback
- **地址**：`cli.py#L100-L102,L143`、`server.py#L78-L88`
- **根因与复现**：`main()` 只捕获 `PowerHubError`，启动失败时也没有清理已启动的 BenchLog 与 VirtualPlant。占用端口后启动，输出 traceback 和未关闭会话的警告。
- **修复方向**：启动失败先清理，再给出一行中文错误，退出码 2。
- **回归测试点**：stderr 无 `Traceback`，退出码 2。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-04：启动脚本覆盖配置文件与环境变量
- **地址**：`deploy/start_powerhub.ps1#L1-L17`
- **根因与复现**：参数带默认值并且总是传给 CLI。设置 `POWERHUB_DOMAIN=env.example`、`POWERHUB_PORT=9001` 后直接运行，实际仍为 `--port 8000 --domain localhost`。用 `-File` 方式传 `-ExtraDomain b.com,c.com` 会变成一个无效域名。
- **修复方向**：只传递用户明确给出的参数，并拆分逗号。
- **回归测试点**：用假的 `uv` 检查三种调用的实际参数。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-05：Caddy 示例与 README 方案 B 不一致
- **地址**：`deploy/Caddyfile.example#L5-L16`、`README.md#L89`
- **根因与复现**：README 使用 `--domain tools.example.com`，示例却写 `loop.example.com` 等，解析结果全部是门户。`header_up Host {host}` 还会去掉端口，非 443 端口时 Origin 校验必然失败。
- **修复方向**：统一为 `*.tools.example.com`，删除 Host 改写（Caddy 默认原样传递）。
- **回归测试点**：示例中的每个域名都能解析到对应服务。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-06：`public_scheme` 会被请求头覆盖
- **地址**：`router.py#L35-L43`
- **根因与复现**：配置注释写“留空时自动识别”，实际请求头优先：`public_scheme=https` 且 `X-Forwarded-Proto: http` 时得到 `http`。伪造该请求头只影响请求者自己看到的链接，没有安全影响。
- **修复方向**：配置了就以配置为准。
- **回归测试点**：两者冲突时取配置值。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-07：接口泄露本机绝对路径
- **地址**：`services/__init__.py#L75-L79`、`benchlog_svc.py#L97`、`bomguard_svc.py#L320-L321`、`spicelab_svc.py#L262`
- **根因与复现**：任意未知 Host（包括 DNS 重绑定的域名）都会落到门户，`/api/status` 返回 `root_dir`、`workspace`；rails 解析失败时错误信息含 `C:\Users\<用户名>\...\Temp\...`。未知 Host 落到门户本身是有意设计，用于显示访问说明。
- **修复方向**：状态中去掉路径，错误信息把临时目录还原为用户的文件名，LTspice 只返回程序名。
- **回归测试点**：状态与错误响应中不含盘符路径。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-08：SpiceLab 页面轮询中断与重复提交
- **地址**：`web/spicelab.js#L20-L41,L133-L146`
- **根因与复现**（无头 Chrome）：`schedulePoll` 没有捕获异常，断网一次后恢复，5 秒内轮询 0 次；运行按钮不禁用，连点 3 下产生 3 个任务。
- **修复方向**：失败后继续轮询并提示；页面隐藏时暂停；提交期间禁用按钮。
- **回归测试点**：浏览器中模拟断网恢复与连点。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`（`tests/test_browser.py#L223`，无头 Chrome 连点 3 下只产生 1 个任务，首次刷新失败可恢复，页面隐藏时暂停）

### PHB-P2-09：同名来源无法区分，Diff 缺少板卡名
- **地址**：`radarflow_svc.py#L142`、`web/spicelab.js#L95-L108`、`web/bomguard.html#L61-L81`
- **根因与复现**：两个输出目录都叫 `out`，页面显示的来源相同；SpiceLab 完全不显示来源。后端 `/api/diff` 支持 `board`，页面没有输入框，多板 `.epro2` 无法在页面对比。同名内容不会互相覆盖，两份都会列出。
- **修复方向**：显示“在线生成”或“项目名/out”；Diff 表单补上板卡名。
- **回归测试点**：两处来源标签不同；页面含板卡名输入框。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`（`tests/test_browser.py#L135` 用合成双板工程实测遗漏板卡、填写 `MOCK-B`、生成并查看 Diff。来源编号见 `tests/test_integration.py#L188,L226`）

### PHB-P2-10：失败被显示为正常
- **地址**：`spicelab_svc.py#L234`、`benchlog_svc.py#L86-L88`、`bomguard_svc.py#L221`
- **根因与复现**：全部仿真失败时任务仍为绿色“已完成”（命令行版此时退出码为 3）；BenchLog 记录读取失败时显示“归档 0 条”；BOMGuard 报告超过 100 份后总数停在 100。
- **修复方向**：增加“无有效结果”状态；读取失败时说明原因；总数与列表上限分开。
- **回归测试点**：以上三种情况。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-11：示例雷达几乎为空
- **地址**：`radarflow_svc.py#L48,L269-L298`
- **根因与复现**：示例数据日期为 2026-01，渲染却用当前时间。11 条候选中 5 条因“超出时间窗口”被过滤，只剩 1 张卡片；README 用固定时间 `2026-01-10` 时为 3 张。随时间推移会变成 0 张。
- **修复方向**：示例使用与 README 相同的固定时间。
- **回归测试点**：示例渲染得到 3 张卡片。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-12：HTTP 细节
- **地址**：`portal.py#L108`、`bomguard_svc.py#L225`、`radarflow_svc.py#L170`、`spicelab_svc.py#L249`、`proxy.py#L130-L131`、`router.py#L11-L22`
- **根因与复现**：对门户和三个工作台发 `HEAD /` 返回 404（常见于可用性探测）；VirtualPlant 拒绝跨站握手的 403 被改写为 502；`Host: u@bom.example.com`、`bom.example.com/x` 仍会被解析并路由。
- **修复方向**：HEAD 按 GET 处理；保留上游握手状态码；含非法字符的 Host 视为无效，返回 400。
- **回归测试点**：以上各项。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-13：测试盲区与文档
- **地址**　`tests/test_proxy_live.py#L38`、`tests/test_radarflow_web.py#L26`、`tests/test_spicelab_web.py#L25`、`README.md#L99-L115`、根 `README.md#L18`。
- **根因与复现**　首轮 `uv run pytest -v` 收集 12 项，已有部分拒绝路径校验，但未覆盖第 5 节的组合场景。对照测试名和用例正文可核对缺口。
- **修复与回归目标**　逐项补足第 5 节的场景，核对两处 README 与实际收集数、适用环境和部署约束。
- **跟踪**：`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`（第 5 节 11 项均有自动化场景，实际覆盖和环境限制见第 6 至 10 节）

## 4. 首轮交叉检查与复核结论

下表区分首轮观察和第二轮变更。涉及 HTTPS 的测试只在本机模拟隧道转发头，未连接外部身份服务。

| 检查项 | 结论 |
|---|---|
| HTTPS 隧道请求头 | `Host` + `Origin: https://…` + `X-Forwarded-Proto: https` 下，BenchLog POST 与 VirtualPlant `/ws` 均通过校验，跨站 Origin 被拒绝 |
| VirtualPlant 覆盖时机 | `recorder.store` 与 `web.opt` 在 `app.start()` 之前替换，存档目录、端口、域名均生效；`enable_extra_protocols: true` 可正常启动 |
| 路径边界 | 首轮覆盖普通越界路径。Windows `index.html::$DATA` 当时仍能读到公开页面，第二轮拒绝含冒号的路径段。新增目录联接实跑，详见 `PHB-P0-03`。 |
| 代理路径 | 编码字符原样转发；`@evil/`、绝对 URL 不会访问外部主机 |
| 子域名解析 | IPv4、IPv6、`*.ts.net` 和未配置的单标签主机名仅进入门户。第二轮补测空端口和连续尾点，畸形 Host 返回 400，未配置的其他多标签域名返回 404。 |
| 同一秒重复提交 | 60 个并发示例请求生成 120 份报告，编号全部唯一 |
| 文件校验与清理 | 空文件、坏压缩包、坏 Excel 返回 400；临时目录没有残留 |
| 连接异常断开 | 5 次强制中断后上游会话数归零 |
| 前端 | 页面用 `textContent` 构建，未发现 DOM 注入；没有外部资源；375 px 宽度下四个页面都没有横向溢出 |

## 5. 测试盲区清单

修复前没有覆盖、需要补充的场景：

1. HTTPS 隧道请求头经代理访问 BenchLog 与 VirtualPlant。
2. 跨站 POST、各类响应的 CSP、恶意报告隔离。
3. `Expect`、上游中断、大文件流式转发、超限响应。
4. WebSocket 关闭码、失联清理、有连接时停服。
5. 畸形上传与特殊文件名、累计大小限制。
6. 结果文件损坏时的列表与门户。
7. 并发渲染的文件完整性、输出目录索引。
8. 仿真队列去重、上限、取消与停服清理。
9. `powerhub check` / `routes` / `serve` 命令行与启动脚本。
10. 配置类型错误、未知键、规则文件生效。
11. 浏览器中的轮询恢复与重复提交。

## 6. 第二轮复核（2026-12-27）

起点为上一轮的 37 项测试和 3 个未勾选的回归项。本轮仍在 `main` 的 `d9d553d` 上工作，PowerHub 尚未被 Git 跟踪。以下行号对应第一轮修复后的快照，路径相对 `PowerHub/`。只在临时目录使用合成数据和受控故障，不接入公网，也不改变其他七个项目。原有问题的追加检查沿用原编号，不重复计数。

| 编号 | 级别 | 状态 | 文件与行号 | 复核结论 |
|---|---|---|---|---|
| `PHB-P0-03` | P0 | 已修复 | `src/powerhub/services/spicelab_svc.py#L149-L161` | 目录联接会让实验和报告索引越过配置目录 |
| `PHB-P1-16` | P1 | 已修复 | `src/powerhub/services/spicelab_svc.py#L87-L101` | 生成失败会混合新数据和旧报告 |
| `PHB-P1-17` | P1 | 已修复 | `src/powerhub/services/spicelab_svc.py#L119-L140,L269-L271,L351-L355` | 重启后队列停摆，完成历史超限 |
| `PHB-P1-18` | P1 | 已修复 | `src/powerhub/services/radarflow_svc.py#L83-L86,L149-L152` | 同一主题改模式后指向旧 Markdown |
| `PHB-P1-19` | P1 | 已修复 | `src/powerhub/services/bomguard_svc.py#L180-L193` | 写盘失败残留半份归档 |
| `PHB-P1-20` | P1 | 已修复 | `src/powerhub/services/spicelab_svc.py#L198-L213` | 仿真报告通过数长期显示 0 |
| `PHB-P2-14` | P2 | 已修复 | `src/powerhub/cli.py#L44-L48,L78,L103-L112` | check 对缺失预设报就绪，routes 忽略配置协议 |

### PHB-P0-03 目录范围在索引和写入时不一致
- **定位**　`src/powerhub/services/{bomguard_svc.py#L200-L207,radarflow_svc.py#L83-L86,L123-L129,spicelab_svc.py#L87-L89,L154-L161,L187-L198}`。
- **实跑与根因**　在独立临时目录中，用 Windows 目录联接把一份 MOCK 结果和一份复制的 `filter_ac` 示例映射到索引根下。RadarFlow、BOMGuard 和 SpiceLab 实验发现各列出 1 项。下载时已有 `resolve()` 检查，但 `is_dir()` / `is_file()` 会跟随联接，索引、运行和输出未执行同样检查。需要本机已有特殊目录布局，未执行任何外部实验，未证实远程可建立联接。
- **修复与回归目标**　对发现、读、写和运行前复查采用一致的根目录约束，联接和设备名不入索引，已有目录外文件保持不变。实验依赖文件仍须由可信管理员维护。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-16 SpiceLab 生成失败污染上一版
- **定位**　`src/powerhub/services/spicelab_svc.py#L87-L101` 调用上游 `../SpiceLab/src/spicelab/report.py#L93-L107`。
- **实跑与根因**　在临时目录预置旧 HTML 和 JSON，给 `render_html` 注入写入异常。`write_report` 先覆盖 JSON 再生成 HTML，最终 JSON 已变、HTML 仍是旧版。服务还在运行前清理旧日志。
- **修复与回归目标**　在 PowerHub 侧先生成整套临时结果，再发布。失败保留旧版，生成期间读者不接触半成品，同时确认报告 CSV 和 JSON 仍可读。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-17 队列重启与历史上限
- **定位**　`src/powerhub/services/spicelab_svc.py#L119-L140,L242-L271,L351-L355`。
- **实跑与根因**　同一个服务依次 start、stop、start 后让出一次事件循环，工作任务已结束。关闭事件未重置，排队项仅改状态，未出队和配平计数。将历史上限设为 1，串行完成 2 个 MOCK 任务，保留了 2 条，因为只在下一次提交前裁剪。
- **修复与回归目标**　停服等待执行器退出，清空等待队列并结清计数。重复启动只保留一个工作任务，结束时立即裁剪。验证重启可完成新任务，旧任务不会重放。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-18 看板和旧 Markdown 混用
- **定位**　`src/powerhub/services/radarflow_svc.py#L72-L86,L126-L152`。
- **实跑与根因**　向实体示例目录加入上一轮的 `radar.md` 再渲染，`markdown_url` 仍指向 `radar.md`。旧文件未失效，索引只按固定顺序取第一个文件。
- **修复与回归目标**　按模式选择并发布匹配的 Markdown，保证并发生成和写入失败时旧版仍完整，保留目录内非工具生成文件。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-19 BOMGuard 归档未完成就对外可见
- **定位**　`src/powerhub/services/bomguard_svc.py#L180-L193`。
- **实跑与根因**　给 `Path.write_text` 注入模拟磁盘异常，捕获后报告根下仍有 1 个新目录。正式目录在文件成功写出前创建。
- **修复与回归目标**　先写隔离的临时目录，成功后整体重命名。验证故障恢复、同一时刻并发提交和超过 100 份时的计数。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-20 仿真通过数判定口径错误
- **定位**　`src/powerhub/services/spicelab_svc.py#L198-L213`，对照 `../SpiceLab/src/spicelab/experiment.py#L68-L70`。
- **实跑与根因**　读取已有 `filter_ac/grid` 的 143 条仿真记录，10 条 `safe`、5 条 `marginal`、128 条 `fail`。旧代码仅计 `pass`，因此得出 0，按上游 `Record.passed` 应为 15。另有 `buck_tran/grid` 36 条，实际通过 23 条。
- **修复与回归目标**　上游的安全和临界结果均计入通过，保留旧格式 `pass`。实际读取 5 份已有报告核对计数，并用 MOCK 报告在浏览器验收。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-14 配置校验和命令行输出失真
- **定位**　`src/powerhub/config.py#L209-L211,L243-L265`、`src/powerhub/cli.py#L44-L48,L78,L103-L112`、`web/bomguard.html#L47`。
- **实跑与根因**　不存在的 `virtualplant.preset` 仍通过 check（0），`port: 1.5` 被截成 1，`public_scheme: http` 下 routes 对自定义域仍打印 HTTPS。检查只看目录，命令另行推断地址。BOM 页面还将配置的默认规则称为内置规则。
- **修复与回归目标**　检查实际启动所需文件，拒绝非法配置类型，命令按配置展示，页面与默认规则来源一致。覆盖退出码、入口域名和部署模板。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### 原编号追加证据
- `PHB-P0-01 / P2-06 / P2-12`　`src/powerhub/http_util.py#L67-L75` 的模拟请求遇到无效 IPv6 Origin 返回 500，协议不同仍进入业务校验。`src/powerhub/router.py#L14-L25,L74-L85` 将空端口和连续尾点当作正常名称，未知外域仍映射到门户。统一校验协议、主机、端口和可信代理来源。
- `PHB-P0-02`　`src/powerhub/http_util.py#L26-L31` 报告已有沙箱，但脚本仍允许任意内联内容。按可信模板脚本取哈希并回归正常交互。这里只确认响应策略，未证明上传可注入脚本。
- `PHB-P1-01`　`src/powerhub/http_util.py#L78-L102` 累计上限已生效，但 `bytearray` 仍会整体复制为 `bytes`。本机用 aiohttp TestServer（限额 10 MiB）接收 128 × 64 KiB 的单文件 MOCK 表单，在处理函数内围绕 `read_form` 启停 `tracemalloc`。修改前峰值 17,261,492 字节，分块写盘后为 1,239,092 字节，文件大小核对为 8,388,608 字节。仅反映此次接收期间的 Python 分配，不代表进程总内存或上游解析峰值。每项单独建目录，文本每项限 64 KiB。回归用发送方等待落盘后才发送结尾，检查成功、空文件、坏工程、类型错误与超限后的清理。
- `PHB-P1-05 / P1-15`　`src/powerhub/proxy.py#L14-L26,L42-L56` 用模拟头过滤，单数 `Trailer` 仍保留。无长度请求仍走整包 `read()`，宜按上游总量限额临时落盘后转发。
- `PHB-P1-09 / P1-16`　版本切换的中间实现曾在严格复跑中返回一次 404（55 通过、1 失败）。`src/powerhub/archive.py#L48-L52,L86-L94` 只有写方重试，Windows 上读方正好打开正在替换的 `.powerhub-current` 时抛 `PermissionError`（errno 13），`src/powerhub/http_util.py#L188-L193` 将其映射为 404。在系统临时目录预写第 0 版，单线程连续发布 200 版仅含序号的 MOCK 报告，主线程同时循环读取，跟踪到 1,401 次成功、4 次同类错误。修复目标为同步进程内的指针读取和替换，报告生成、整份文件读取和重试等待均在锁外。验证并发读无异常、版本不倒退且最终指向最后一版。该中间回归归入既有并发发布问题。
- `PHB-P2-09`　`src/powerhub/http_util.py#L205-L206` 输入两个不同的 `project/out` 路径，标签完全一致。补上来源编号并验证真正的多板表单。

- `PHB-P1-13`　原 YAML 加载器接受重复键，在同一 `spicelab` 节先写 `allow_run: false` 再写 `allow_run: true`，实际读到 `True`。现由 `src/powerhub/config.py#L196-L205,L258-L264` 拒绝重复键，并指出键名和行号。
- `PHB-P2-08`　首轮逻辑将提交和首次列表刷新放在同一错误处理分支。第二轮把已入队的提示与同步错误分开。`web/spicelab.js#L20-L42,L140-L183` 负责防连点、失败后 2 秒重试、切页暂停和恢复。浏览器测试模拟第一次刷新失败，保留“已入队”并等到“已完成”。

### 修复位置与回归索引

以下行号指向第二轮交付版本，第三轮改动后部分行号已移动。可在 `PowerHub/` 中运行 `uv run pytest -v` 查看完整测试名，或按表中测试文件和函数单独运行。`tests/test_regressions.py` 中的编号对应首轮项目。

| 编号 | 修复位置 | 实跑断言与测试位置 |
|---|---|---|
| `PHB-P0-03` | `src/powerhub/archive.py#L16-L46`、`src/powerhub/services/spicelab_svc.py#L121-L125,L203-L216` | `tests/test_integration.py#L118` 直接建立 Windows 目录联接，实验、报告和写入路径均排除联接，外部 MOCK 文件未改变。 |
| `PHB-P1-16` | `src/powerhub/archive.py#L53-L101`、`src/powerhub/services/spicelab_svc.py#L47-L77,L129-L144` | `tests/test_integration.py#L143,L315` 在暂存中模拟写入错误，原报告和索引仍可用。真实交流仿真完成后通过 HTTP 读取 HTML、CSV 和两条 JSON 记录。 |
| `PHB-P1-17` | `src/powerhub/services/spicelab_svc.py#L167-L194,L287-L318,L398-L402` | `tests/test_integration.py#L245,L315` 验证失败恢复、重启、队列结清、完成历史和停服。等待上限为 20，已结束的内存历史上限为 30。 |
| `PHB-P1-18` | `src/powerhub/services/radarflow_svc.py#L73-L80,L112-L150,L186-L193` | `tests/test_integration.py#L188` 验证同名来源和 Markdown 模式。`tests/test_radarflow_web.py#L29` 并发提交同一主题的 4 套 MOCK 输入，核对每版 HTML、JSON、Markdown 及当前下载内容。 |
| `PHB-P1-19` | `src/powerhub/services/bomguard_svc.py#L184-L216` | `tests/test_integration.py#L203` 验证写盘失败无半份归档。预写 99 份后 5 次并发上传所得编号均不同，列表返回 100 项，总数 104。 |
| `PHB-P1-20` | `src/powerhub/services/spicelab_svc.py#L249-L263` | `tests/test_integration.py#L226` 混合状态 4 条中通过 2 条、异常 1 条。`tests/test_browser.py#L200` 验证 143 条合成记录均通过，并检查排序和实际下载的 CSV。 |
| `PHB-P2-14` | `src/powerhub/config.py#L267-L295`、`src/powerhub/cli.py#L44-L105`、`web/bomguard.html#L47` | `tests/test_integration.py#L271` 校验端口、缺失预设、协议、导出规则和部署模板。`tests/test_regressions.py#L430,L441,L458` 校验命令行退出码、PowerShell 参数和 Caddy 域名映射。 |

### 重点复测记录

- **并发和中途失败**　`src/powerhub/archive.py#L50-L57,L92-L101` 只在读取和替换指针时互斥。修复后重做 200 次发布，4 个线程共读取 813 次，无失败、无版本倒退，最终均为第 200 版。`tests/test_integration.py#L165` 固化版本顺序检查，`tests/test_regressions.py#L324` 继续核对完整的 HTML 结尾。
- **请求与代理**　`src/powerhub/server.py#L122-L137`、`src/powerhub/http_util.py#L88-L134`、`src/powerhub/proxy.py#L42-L95`。`tests/test_integration.py#L33,L52,L72,L96` 验证协议、端口、回环代理信任、逐跳头、无长度请求和边收边写。`tests/test_regressions.py#L92,L135,L205,L238,L261` 通过本机 HTTP 与 WebSocket 连接验证 HTTPS 转发头、上限、心跳、关闭、20 MiB 代理请求和上游中断。`tests/test_proxy_live.py#L38` 验证 MOCK 图片归档、波形二进制帧，以及调参记录的保存、列举和指定目录落盘。
- **浏览器与报告**　`src/powerhub/http_util.py#L32-L45` 只从已安装模板计算脚本哈希。BOMGuard 与 SpiceLab 使用不带 `allow-same-origin` 的沙箱，RadarFlow 为跟进状态保留同源存储。`tests/test_browser.py#L113,L135,L165,L200,L223` 在独立 Chrome 配置中验证 375 × 812 视口、四个页面宽度、多板 MOCK 工程、搜索筛选、沙箱来源、排序下载、刷新后跟进状态、未授权脚本阻止和轮询恢复。
- **本机仿真**　`tests/test_integration.py#L293,L315` 在 Windows 检查进程的执行速度限速位已关闭。一次 VirtualPlant 短时样本的速度为 0.01979，目标 0.02，`lagging=False`。LTspice 24.0.12 使用临时示例副本完成 2 个交流仿真点，错误 0。另一次瞬态作业在运行时停服，排队作业同步取消。该次停服耗时 0.117 秒，本次启动的 3 个子进程全部退出，仿真工作目录为空。以上是软件仿真和进程观察，未采集硬件实测数据。

### 最终验收命令与结果

在 `D:\PowerTools\PowerHub` 使用 Windows PowerShell 5.1.22621.4391、Python 3.14.3 和 pytest 9.2.0，设置 `UV_OFFLINE=1`。三轮完整测试顺序运行，每轮 57 项均通过，无跳过。PowerShell 启动脚本测试遵循本机默认执行策略，未更改策略。

| 实际命令 | 最终结果 | 退出码 |
|---|---|---:|
| `uv run pytest -v` | 57 passed，46.36 秒，包含 5 项浏览器回归和真实 LTspice 测试 | 0 |
| `uv run pytest` | 57 passed，47.16 秒 | 0 |
| `uv run pytest -W error -q --tb=short` | 57 passed，46.84 秒，警告视为错误 | 0 |
| `uv run powerhub check` | 7 个工具均就绪，检测到 LTspice | 0 |
| `uv run powerhub routes --domain example.com` | 8 个 HTTPS 入口、18 条主机名规则、1 条 404 兜底规则 | 0 |
| `uv lock --check --offline` | 26 个包，锁文件与声明一致 | 0 |

另用 Python 3.11 语法模式解析了 26 个源码与测试文件。此检查不替代 Python 3.11 运行时测试。工作区起止均为 `main` 的 `d9d553d`，其他七个项目的 `git status --porcelain` 清单摘要一致，暂存区为空。整个 PowerHub 目录在复核前后均未跟踪，以下清单按实际编辑记录整理。

### 第二轮文件清单

- 新增 `src/powerhub/archive.py`、`tests/test_integration.py`、`tests/test_browser.py`。
- 更新 `src/powerhub/` 下的 `cli.py`、`config.py`、`http_util.py`、`portal.py`、`proxy.py`、`router.py`、`server.py`，以及 `services/` 下的 `__init__.py`、`benchlog_svc.py`、`bomguard_svc.py`、`radarflow_svc.py`、`spicelab_svc.py`、`virtualplant_svc.py`。
- 更新 `web/` 下的 `bomguard.html`、`portal.html`、`radarflow.html`、`shared.css`、`spicelab.html`、`spicelab.js`，以及 `config/powerhub.yaml`、`pyproject.toml`、`uv.lock`。声明已直接使用的 `multidict`，将使用 `ClientWSTimeout` 的 aiohttp 最低版本调整为 3.12。
- 更新 `tests/` 下的 `test_portal_and_static.py`、`test_proxy_live.py`、`test_radarflow_web.py`、`test_regressions.py`，以及本报告、项目 README 和根 `../README.md` 的 PowerHub 状态行。未更改其他七个项目，未暂存、提交或推送。

## 7. 第三轮复核（2026-12-27）

起点为第二轮交付版本（57 项测试通过，`main` 的 `d9d553d`，PowerHub 未跟踪）。以下行号对应修复前的该版本，路径相对 `PowerHub/`。复现只在系统临时目录中进行，数据均为 MOCK。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `PHB-P1-21` | P1 | 已修复 | `src/powerhub/archive.py#L72-L90`、`src/powerhub/services/bomguard_svc.py#L241,L254`、`src/powerhub/services/radarflow_svc.py#L196` | 新文件被其他程序短暂占用时，整份结果丢失 |
| `PHB-P1-22` | P1 | 已修复 | `src/powerhub/archive.py#L35-L41`、`src/powerhub/services/spicelab_svc.py#L41,L409-L412` | 中文或带空格的实验、报告目录被静默隐藏 |
| `PHB-P2-15` | P2 | 已修复 | `deploy/start_powerhub.ps1#L8,L21-L22` | 重定向启动脚本的输出后，服务无法启动 |
| `PHB-P2-16` | P2 | 已修复 | `src/powerhub/cli.py#L113-L122,L134-L136`、`src/powerhub/server.py#L142-L143` | 重定向的日志一直为空，客户端断线却记录整段 traceback |
| `PHB-P2-17` | P2 | 已修复 | `src/powerhub/cli.py#L123-L130` | Ctrl+Break 直接结束进程，不执行停服清理 |

### PHB-P1-21 文件被短暂占用时结果丢失
- **定位**　`src/powerhub/archive.py#L72-L90` 的两次目录重命名，以及 `src/powerhub/services/bomguard_svc.py#L241,L254`、`src/powerhub/services/radarflow_svc.py#L196` 的上传临时目录清理。
- **根因**　Windows 上只要目录内有文件被其他程序打开，重命名目录就会失败。第二轮只给指针替换加了重试，两次目录重命名没有。上传临时目录清理失败时，异常会盖过已经算出的结果。
- **复现**　发布期间另开句柄占用新报告 0.3 秒，首次生成和再次生成都抛 `PermissionError`，结果丢失并残留 `.phb-*` 目录。检查完成后占用上传文件 0.4 秒，`/api/check` 返回 500。占用由测试脚本模拟，未确认本机哪个索引或杀毒程序会触发。
- **修复方向与回归测试点**　限时重试目录重命名，仍不删除任何已有报告。清理失败不影响结果。覆盖首次生成、再次生成和上传三种情况。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P1-22 中文目录被静默隐藏
- **定位**　`src/powerhub/archive.py#L35-L41`、`src/powerhub/services/spicelab_svc.py#L41,L409-L412`、`src/powerhub/services/radarflow_svc.py#L36,L177-L179`。
- **根因**　列表只接受 ASCII 字母、数字和 `._-`。SpiceLab 命令行用实验目录名作为输出目录名，没有这个限制。
- **复现**　实验目录 `滤波器 二阶` 与报告目录 `降压` 各放一份 MOCK 内容，2 个实验只列出 1 个，1 份报告一份也没有列出，页面和日志都没有提示。
- **修复方向与回归测试点**　接受所有合法的 Windows 目录名，保留点开头、设备名、分隔符和目录联接的限制。覆盖列表、运行、索引和 `/view/` 访问。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-15 启动脚本重定向后失败
- **定位**　`deploy/start_powerhub.ps1#L8,L21-L22`。
- **根因**　脚本设置了 `$ErrorActionPreference = "Stop"`。PowerShell 5.1 重定向时会把原生程序的 stderr 包装成错误，`uv` 输出第一行进度就终止脚本。
- **复现**　用向 stderr 写一行的假 `uv` 运行脚本，直接运行退出码为 0，加 `*> file` 或 `2>&1` 后退出码为 1。
- **修复方向与回归测试点**　运行 `uv` 时不使用 `Stop`。验证重定向后仍返回 `uv` 的退出码，找不到 `uv` 时退出码非 0。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-16 日志缺失与误报
- **定位**　`src/powerhub/cli.py#L113-L122,L134-L136`、`src/powerhub/server.py#L142-L143`。
- **根因**　输出到文件时 Python 使用块缓冲。分发函数把客户端断线的 `ConnectionResetError` 原样抛出，aiohttp 按服务端错误记录。
- **复现**　`powerhub serve` 重定向到文件，6 秒后日志为 0 字节。上传到一半断开连接，日志出现完整的 `ConnectionResetError` traceback。
- **修复方向与回归测试点**　按行输出。确认客户端已断开后只记一行信息，其他连接错误照旧上报。覆盖直接处理和代理两种上传。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-17 Ctrl+Break 不清理
- **定位**　`src/powerhub/cli.py#L123-L130`。
- **根因**　只处理 Ctrl+C。Windows 的 Ctrl+Break 默认立即结束 Python 进程。
- **复现**　真实 `buck_tran` 仿真运行时发送 Ctrl+Break，进程 0.02 秒内以 `0xC000013A` 退出，没有停止提示，残留 1 个仿真工作目录和 1 个 `.phb-*` 目录。LTspice 子进程随后也已退出，没有出现残留进程。
- **修复方向与回归测试点**　Ctrl+Break 和关闭控制台窗口都执行正常停服。用真实 LTspice 作业验证退出码为 0 且没有临时目录残留。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### 原编号追加证据
- `PHB-P1-12`　`src/powerhub/http_util.py#L121,L149-L156` 没有处理无法解码的文件名。直接发送 GBK 字节的文件名时返回 500，日志为 `UnicodeEncodeError: surrogates not allowed`。Windows 自带的 `curl.exe` 上传 `板卡.csv` 返回 201，未受影响。
- `PHB-P2-14`　`src/powerhub/cli.py#L44-L69,L80-L89`。`routes --extra-domain b.example` 的输出没有 `b.example`。测试计划和规则文件内容无效时，`check` 仍显示“就绪”并返回 0。
- `PHB-P2-10`　`web/bomguard.js#L61-L66`。接口只返回最近 100 份报告和总数，页面没有使用总数，较早的报告不显示也没有说明。

### 修复位置与回归索引

以下行号指向第三轮交付版本，第四轮改动后部分行号已移动。新增测试在修复前的代码上均先确认失败，历史总数和关闭窗口两项除外，它们是修复后补充的。其中 `routes` 一项当时因函数签名不同而失败，缺少域名的问题由命令行单独复现。

| 编号 | 修复位置 | 测试位置与断言 |
|---|---|---|
| `PHB-P1-21` | `src/powerhub/archive.py#L55-L66,L87-L116`、`src/powerhub/http_util.py#L69-L74,L108-L123,L139-L142` | `tests/test_operations.py#L55,L66`。占用新报告或上传文件 0.4 秒，首次生成、再次生成和检查均成功，没有残留临时目录。 |
| `PHB-P1-22` | `src/powerhub/archive.py#L22-L24,L41-L47`、`src/powerhub/services/spicelab_svc.py#L408`、`src/powerhub/services/radarflow_svc.py#L174` | `tests/test_operations.py#L87`。目录 `滤波器 #2 100%` 可列出、提交和打开，点开头、设备名、反斜杠和空字符返回 400。 |
| `PHB-P2-15` | `deploy/start_powerhub.ps1#L19-L27` | `tests/test_operations.py#L153`。重定向后返回假 `uv` 的退出码 3，日志含完整参数。找不到 `uv` 时退出码非 0。 |
| `PHB-P2-16` | `src/powerhub/cli.py#L179-L182`、`src/powerhub/server.py#L142-L148` | `tests/test_operations.py#L169,L221`。服务运行中即可从日志文件读到启动信息。直接处理和代理的上传中断后没有错误日志。 |
| `PHB-P2-17` | `src/powerhub/cli.py#L122-L176` | `tests/test_operations.py#L169`。真实 `buck_tran` 作业运行时，用 Ctrl+Break 和关闭窗口两种方式停服，日志有停止提示，工作目录和暂存目录均为空。 |
| `PHB-P1-12` | `src/powerhub/http_util.py#L170-L179` | `tests/test_operations.py#L115`。GBK 字节的文件名返回 201，无法解码的字符换成下划线。 |
| `PHB-P2-14` | `src/powerhub/cli.py#L52-L119`、`src/powerhub/services/virtualplant_svc.py#L23-L35` | `tests/test_operations.py#L127,L143`。计划、规则、预设、协议配置任一无效时显示“无效”并返回 1，`check` 与服务启动使用同一加载函数。`routes` 列出两个域名的 36 条主机名。 |
| `PHB-P2-10` | `web/bomguard.js#L28,L59-L61,L69` | `tests/test_browser.py#L165`。100 份时没有提示，101 份时页面显示总数和“仅显示最近 100 份”。 |

### 补充实测

- **关闭窗口**　在独立的隐藏控制台中，分别直接启动和经 `uv run` 启动服务，真实仿真运行时向窗口发送关闭消息。两次都在约 0.3 秒内停止，日志有停止提示，端口释放，没有残留 LTspice 进程和临时目录。此时退出码由 Windows 定为 `0xC000013A`。
- **中文目录仿真**　在临时目录中把 `filter_ac` 示例复制为 `滤波器 二阶`，用 LTspice 24.0.12 完成 2 个交流仿真点，错误 0，报告可从列表打开。结果属于仿真数据。
- **畸形查看路径**　对 SpiceLab 和 RadarFlow 的 `/view/` 各发送 10 种路径，包括原始 GBK 字节、编码后的上级目录、盘符和备用数据流，全部返回 400 或 404。
- **Python 3.12**　在系统临时目录按锁文件版本和哈希安装依赖，用 Python 3.12.10 以 `-W error` 运行，69 项通过，75.34 秒。环境用后已删除，没有在其他项目中写入文件。安装依赖时访问了 PyPI，测试本身只使用回环地址。

### 第三轮验收命令与结果

在 `D:\PowerTools\PowerHub` 使用 Windows PowerShell 5.1.22621.4391、Python 3.14.3，设置 `UV_OFFLINE=1`，按顺序运行。每轮 69 项，无跳过。

| 实际命令 | 最终结果 | 退出码 |
|---|---|---:|
| `uv run pytest -v` | 69 passed，65.35 秒，包含 6 项浏览器回归和真实 LTspice 测试 | 0 |
| `uv run pytest` | 69 passed，63.39 秒 | 0 |
| `uv run pytest -W error -q --tb=short` | 69 passed，65.81 秒，警告视为错误 | 0 |
| `uv run powerhub check` | 7 个工具均就绪，检测到 LTspice | 0 |
| `uv run powerhub routes --domain example.com` | 8 个 HTTPS 入口、18 条主机名规则、1 条 404 兜底规则 | 0 |
| `uv run powerhub routes --domain example.com --extra-domain b.example` | 两个域名共 36 条主机名规则、1 条 404 兜底规则 | 0 |
| `uv lock --check --offline` | 26 个包，锁文件与声明一致 | 0 |

另用真实的 `deploy/start_powerhub.ps1` 和 `uv` 将输出重定向到文件，日志中文正常，门户返回 200，关闭窗口后写入停止提示并释放端口。

### 第三轮文件清单

- 新增 `tests/test_operations.py`。
- 更新 `src/powerhub/` 下的 `archive.py`、`cli.py`、`http_util.py`、`server.py`，`services/` 下的 `bomguard_svc.py`、`radarflow_svc.py`、`spicelab_svc.py`、`virtualplant_svc.py`，以及 `web/bomguard.js`、`deploy/start_powerhub.ps1`。
- 更新 `tests/test_browser.py`、`tests/test_integration.py`，以及本报告、项目 README 和根 `../README.md` 的 PowerHub 状态行。其他七个项目的 `git status --porcelain` 清单摘要与前两轮一致，未暂存、提交或推送。

## 8. 第四轮复核（2026-12-27）

起点为第三轮交付版本（69 项测试通过，`main` 的 `d9d553d`，PowerHub 未跟踪）。本轮补测此前列为未验证、但本机可以完成的场景。问题位置的行号对应修复前的版本。负载和强制结束测试使用临时目录、回环地址和 MOCK 数据。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `PHB-P2-18` | P2 | 已修复 | `src/powerhub/archive.py#L27-L52`、`src/powerhub/http_util.py#L187-L190`、`src/powerhub/services/bomguard_svc.py#L193-L206` | 历史报告越多，门户和 BOM 页面越慢 |
| `PHB-P2-19` | P2 | 已修复 | `src/powerhub/archive.py#L87-L116`、`src/powerhub/http_util.py#L117-L123`、`src/powerhub/cli.py#L77-L119` | 旧版报告占用和异常退出的残留没有任何提示 |

### PHB-P2-18 历史报告变多后页面变慢
- **定位**　`src/powerhub/archive.py#L27-L52` 的 `local_path`、`directories` 和 `local_file`，由 `src/powerhub/services/bomguard_svc.py#L193-L206` 对每份报告调用。
- **根因**　列出一份报告要做 3 次路径检查，每次都重新解析根目录和目标的真实路径。门户每次读取状态也会完整列一遍。报告不会自动删除，耗时随数量线性增加。
- **复现**　单独列出 2000 份 MOCK 报告约 2.6 秒，剖析显示约 60% 的时间在解析真实路径。8 分钟混合负载下，报告达到约 1170 份时状态接口 p95 为 6.9 秒，约 1500 份时为 7.8 秒，最差一次 24.7 秒。
- **修复方向与回归测试点**　批量列目录时只扫描一次，用 Windows 的重解析标记排除符号链接和目录联接。单个路径的读写保留原有的严格检查。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-19 占用和残留不可见
- **定位**　`src/powerhub/archive.py#L87-L116`、`src/powerhub/http_util.py#L117-L123`、`src/powerhub/cli.py#L77-L119`。
- **根因**　旧版本按设计保留，进程被强制结束时来不及清理，但没有任何命令或页面显示它们。
- **复现**　真实 `buck_tran` 仿真和一次上传进行中时，用 `taskkill /F` 结束服务。LTspice 算完当前点后自行退出，5.6 秒后已无进程。残留 `spicelab_*`、`powerhub_upload_*` 和 `.phb-*` 目录各 1 个，其中上传目录含用户文件。
- **修复方向与回归测试点**　`powerhub check` 只读列出各工具占用、旧版本数量与大小、临时目录的路径。不自动删除，因为无法确认这些目录是否正被其他进程使用。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### 修复位置与回归索引

以下行号指向第四轮交付版本，第五轮改动后部分行号已移动。

| 编号 | 修复位置 | 测试位置与断言 |
|---|---|---|
| `PHB-P2-18` | `src/powerhub/archive.py#L43-L65`、`src/powerhub/http_util.py#L188-L191` | `tests/test_operations.py#L240`。列出 200 份报告时路径解析少于 10 次，旧实现为 1200 次。目录联接仍由 `tests/test_integration.py#L118` 验证不会列出。 |
| `PHB-P2-19` | `src/powerhub/archive.py#L68-L96`、`src/powerhub/cli.py#L81-L111,L154-L155` | `tests/test_operations.py#L254`。发布 3 次后显示 2 个旧版本、2.0 MiB，列出 3 个临时目录的路径，且其中文件未被改动。 |

### 补充实测

- **列表耗时**　单独访问时，1000 份从约 1.3 秒降到 0.25 秒，2000 份从约 2.6 秒降到 0.54 秒。
- **持续负载**　真实服务进程承受 10 分钟混合负载，包括 8 个波形连接（其中 4 个反复重连）、上传检查、2 MB 图片归档、主题渲染、状态轮询和中断上传。共 3655 次普通请求，状态码全部符合预期，日志没有 traceback。停止新增后的 4 分钟内有 1175 份报告，状态接口 p95 为 1.2 至 1.7 秒，私有内存在 66.9 至 69.1 MiB 之间，句柄约 300 个，没有持续上升。停服用时 0.28 秒，没有临时目录残留。
- **大文件并发**　4 个 66 MiB 的 MOCK 图片上传同时提交，1.6 秒内全部归档，期间其他页面最慢 136 毫秒。进程内存峰值 652 MiB，完成后回到 58 MiB。
- **完整瞬态扫参**　`buck_tran` 的 `grid` 模式用 LTspice 24.0.12 跑完 36 个点，用时 50.5 秒，错误 0，通过 23 个。结果属于仿真数据。
- **Python 版本**　在系统临时目录安装独立的 Python 3.11.17 和 3.13.16，并使用本机的 3.12.10，按锁文件版本和哈希安装依赖。下载解释器和依赖时访问了外网，测试只使用回环地址。临时环境用后删除。

### 第四轮验收命令与结果

在 `D:\PowerTools\PowerHub` 使用 Windows PowerShell 5.1.22621.4391、Python 3.14.3，设置 `UV_OFFLINE=1`，按顺序运行。每轮 71 项，无跳过。

| 实际命令 | 最终结果 | 退出码 |
|---|---|---:|
| `uv run pytest -v` | 71 passed，59.31 秒 | 0 |
| `uv run pytest` | 71 passed，56.57 秒 | 0 |
| `uv run pytest -W error -q --tb=short` | 71 passed，56.50 秒，警告视为错误 | 0 |
| `uv run powerhub check` | 7 个工具均就绪，检测到 LTspice，没有残留临时目录 | 0 |
| `uv run powerhub routes --domain example.com` | 8 个 HTTPS 入口、18 条主机名规则、1 条 404 兜底规则 | 0 |
| `uv lock --check --offline` | 26 个包，锁文件与声明一致 | 0 |

其他 Python 版本同样以 `-W error` 运行全部测试，3.11.17 用时 70.59 秒，3.12.10 用时 61.66 秒，3.13.16 用时 66.88 秒，各 71 项通过。

### 第四轮文件清单

- 更新 `src/powerhub/` 下的 `archive.py`、`cli.py`、`http_util.py`，以及 `tests/test_operations.py`。
- 更新本报告、项目 README 和根 `../README.md` 的 PowerHub 状态行。其他七个项目的 `git status --porcelain` 清单摘要与前三轮一致，未暂存、提交或推送。

## 9. 第五轮复核（2026-12-27）

起点为第四轮交付版本（71 项测试通过，`main` 的 `d9d553d`，PowerHub 未跟踪）。本轮重点检查页面在深色模式和出错时的表现、HEAD 请求，以及目录权限和名称的边界情况。问题位置的行号对应修复前的版本。复现使用临时目录、回环地址、MOCK 数据和无头 Chrome。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `PHB-P2-20` | P2 | 已修复 | `web/shared.css#L33-L34,L227-L236,L261-L265` | 深色模式下主按钮和选中标签的文字对比度不足 |
| `PHB-P2-21` | P2 | 已修复 | `web/bomguard.js#L64-L122`、`web/radarflow.js#L55-L102`、`web/spicelab.js#L20-L43,L114-L118`、`web/portal.js#L57-L71` | 出错时页面直接显示浏览器的英文原始错误，看不出该怎么处理 |
| `PHB-P2-22` | P2 | 已修复 | `src/powerhub/proxy.py#L88-L109` | BenchLog 和 VirtualPlant 的 HEAD 请求返回 501、502 |
| `PHB-P2-23` | P2 | 已修复 | `src/powerhub/cli.py#L85-L100` | 归档目录无读取权限时 `check` 抛出 traceback |
| `PHB-P2-24` | P2 | 已修复 | `src/powerhub/services/spicelab_svc.py#L349` | 名称以空格开头的实验能列出，但无法校验和运行 |

### PHB-P2-20 深色模式主按钮对比度不足
- **定位**　`web/shared.css#L33-L34` 的深色主色，`#L227-L236` 的主按钮，`#L261-L265` 的选中标签。
- **根因**　深色模式把主色换成了更亮的蓝，按钮文字仍固定为白色。
- **复现**　在真实 Chrome 中逐个计算四个自有页面可见文字的对比度。浅色模式全部不低于 4.5。深色模式下四页的主按钮和 BOM 页的选中标签均为 2.76，主按钮悬停时为 2.21，低于 WCAG AA 对普通文字要求的 4.5。补充测试时发现，BOM 页输入框的占位文字使用浏览器默认灰色，浅色 4.29，深色 4.01，也不达标。
- **修复方向与回归测试点**　主色上的文字使用单独的颜色变量，深色模式改为深色文字。测试在两种模式下检查四个页面全部可见文字，并检查悬停颜色。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-21 页面显示浏览器的原始错误
- **定位**　`web/bomguard.js#L64-L122`、`web/radarflow.js#L55-L102`、`web/spicelab.js#L20-L43` 先解析 JSON 再检查状态码。`web/spicelab.js#L114-L118` 丢弃服务端返回的错误说明。`web/portal.js#L57-L71` 刷新失败后保留旧卡片，但不说明。
- **根因**　四个页面各自处理请求，都没有区分连接失败、非 JSON 响应和服务端错误。
- **复现**　分三种情况：
  - 选好 BOM 文件并体检一次，修改该文件后再次提交，显示 `处理失败：Failed to fetch`。浏览器拒绝读取选择后被改动的文件，重新选择即可成功，但页面没有提示。
  - 接口返回 HTML 的 502 页面时（替换 `fetch` 模拟隧道故障），BOM、雷达和仿真页均显示 `Unexpected token '<', "<html>502 "... is not valid JSON`。
  - 门户断网后刷新，提示 `Failed to fetch`，7 张卡片仍显示“在线”，没有说明是旧状态。
- **修复方向与回归测试点**　四个页面共用一个请求函数。优先显示服务端的错误说明，其余情况给出中文原因和处理办法，文件被改动时指出文件名。门户注明卡片状态的获取时间。测试覆盖以上三种情况和重新选择文件后的恢复。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-22 代理入口不支持 HEAD
- **定位**　`src/powerhub/proxy.py#L88-L109`。
- **根因**　网关把 HEAD 原样转给上游，BenchLog 和 VirtualPlant 的内嵌服务只实现了 GET。`PHB-P2-12` 只修复了网关自有页面。
- **复现**　对 8 个入口的 `/` 发送 GET 和 HEAD。GET 均为 200，HEAD 在 `bench` 为 501，在 `plant` 为 502，其余为 200。用 HEAD 探活的监控会误报故障。
- **修复方向与回归测试点**　收到 HEAD 时向上游发送 GET，只返回状态码和响应头。测试比较两个入口 GET 与 HEAD 的状态码和长度，并确认响应没有正文、连接可继续使用。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-23 归档目录不可读时 check 崩溃
- **定位**　`src/powerhub/cli.py#L85-L100`，由第四轮的 `PHB-P2-19` 引入。
- **根因**　统计占用时直接列出目录，没有处理权限错误。
- **复现**　对临时的 `render_out_dir` 设置拒绝读取的权限后运行 `powerhub check`，输出 `PermissionError` traceback，后面的残留检查和路由表都没有打印。
- **修复方向与回归测试点**　在对应工具一行写明无法读取，继续输出其余内容，并以退出码 1 结束。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### PHB-P2-24 以空格开头的实验无法运行
- **定位**　`src/powerhub/services/spicelab_svc.py#L349`。
- **根因**　`PHB-P1-22` 修复后列表会显示这类目录，但提交时仍去掉编号两端的空格，与目录名对不上。
- **复现**　实验目录名为 `" 前空格"` 时，`/api/experiments` 能列出，`/api/check` 返回 404。
- **修复方向与回归测试点**　按原样匹配编号。测试对这类目录执行校验、运行和打开报告。
- **跟踪**　`[x] CC复现确认` / `[x] 已修复` / `[x] 回归测试通过`

### 修复位置与回归索引

以下行号指向第五轮交付版本。五项测试在修复前的代码上均先确认失败。

| 编号 | 修复位置 | 测试位置与断言 |
|---|---|---|
| `PHB-P2-20` | `web/shared.css#L11,L36,L229-L238,L263-L267,L305-L307` | `tests/test_browser.py#L152`。两种颜色模式下，四个页面的全部可见文字、占位文字和主按钮悬停状态均不低于 4.5。 |
| `PHB-P2-21` | `web/shared.js#L10-L40`、`web/portal.js#L51-L65`，其余三个页面脚本改用 `api()` | `tests/test_browser.py#L183`。文件改动后提示文件名并可重选恢复，六处 HTML 502、服务端说明、登录页和门户断网均显示对应提示。 |
| `PHB-P2-22` | `src/powerhub/proxy.py#L86-L111` | `tests/test_operations.py#L278`。两个入口的正常路径和 404 路径，HEAD 与 GET 的状态码和长度一致，且没有正文。 |
| `PHB-P2-23` | `src/powerhub/cli.py#L85-L121,L165-L168` | `tests/test_operations.py#L294`。模拟权限错误，确认该行写明无法读取，其余内容照常输出，退出码为 1。 |
| `PHB-P2-24` | `src/powerhub/services/spicelab_svc.py#L349` | `tests/test_operations.py#L88`。以空格开头的目录可以校验、入队和打开报告。 |

随 `PHB-P2-20` 一起调整了两处显示：表格内的按钮不再折成两行，门户、BOM 和雷达页的提示框补上 `role="status"`，与仿真页一致。

### 补充实测

- **真实停服**　门户打开后停止服务再刷新，页面提示无法连接，并注明卡片状态的获取时间。
- **真实目录权限**　对临时目录设置拒绝列出的权限后运行 `powerhub check`，RadarFlow 一行显示“无法读取：拒绝访问”，后续内容完整，退出码为 1。
- **真实仿真**　目录名为 `" 前空格"` 的 `filter_ac` 用 LTspice 24.0.12 跑完 `grid` 模式的 143 个点，错误 0，报告可以打开。结果属于仿真数据。
- **页面截图**　查看了修复后的门户、BOM 和仿真页深色截图，按钮文字清晰，布局正常。

### 第五轮验收命令与结果

在 `D:\PowerTools\PowerHub` 使用 Windows PowerShell 5.1.22621.4391、Python 3.14.3，设置 `UV_OFFLINE=1`，按顺序运行。每轮 76 项，无跳过。

| 实际命令 | 最终结果 | 退出码 |
|---|---|---:|
| `uv run pytest -v` | 76 passed，65.72 秒 | 0 |
| `uv run pytest` | 76 passed，62.75 秒 | 0 |
| `uv run pytest -W error -q --tb=short` | 76 passed，66.42 秒，警告视为错误 | 0 |
| `uv run powerhub check` | 7 个工具均就绪，检测到 LTspice，没有残留临时目录 | 0 |
| `uv run powerhub routes --domain example.com` | 8 个 HTTPS 入口、18 条主机名规则、1 条 404 兜底规则 | 0 |
| `uv lock --check --offline` | 26 个包，锁文件与声明一致 | 0 |
| `uv run --isolated --python 3.12 pytest -W error -q --tb=short` | Python 3.12.10，76 passed，66.38 秒 | 0 |

### 第五轮文件清单

- 新增 `web/shared.js`。
- 更新 `web/` 下的 `shared.css`，以及门户、BOM、雷达和仿真四个页面的 `.html` 与 `.js`。
- 更新 `src/powerhub/` 下的 `cli.py`、`proxy.py`、`services/spicelab_svc.py`，以及 `tests/test_browser.py`、`tests/test_operations.py`。
- 更新本报告、项目 README 和根 `../README.md` 的 PowerHub 状态行。其他七个项目的 `git status --porcelain` 清单摘要与前四轮一致，未暂存、提交或推送。

## 10. 已知边界与尚未验证的场景

- **实际部署**　没有开通 Cloudflare Tunnel、Access、Tailscale 或 Caddy，也未实测外部 TLS、身份会话和移动网络。手机布局使用浏览器视口模拟，切页用可见性事件模拟。隧道返回 HTML 错误页和登录过期由替换 `fetch` 模拟，实际提示取决于外部服务的响应。PowerHub 自身没有登录鉴权，必须对发布的根域名和所有别名配置访问控制。
- **输入与资源**　多板 `.epro2` 和浏览器报表用 MOCK 数据。未用真实工程或手机照片测试。4 个 66 MiB 的 MOCK 上传并发时，进程内存峰值为 652 MiB，主要来自 BenchLog 在内存中解析整个请求。网关的分块读写不能约束下游解析器、压缩文件展开或长期磁盘用量。配置目录及实验、模型和网表依赖须由可信本机用户维护。
- **文件与并发**　亲测 Windows 目录联接。创建普通符号链接时本机权限不足，未单独实测。发布时文件被占用最多重试 5 秒，超过后该次结果仍会失败，已有报告不受影响。文件占用由测试脚本模拟，未用真实杀毒或索引程序验证。指针锁限单个 PowerHub 进程，不涵盖外部程序并发改写。强制结束进程或断电时仍会留下 `.phb-*`、`powerhub_upload_*` 和 `spicelab_*` 临时目录，不会自动删除，`powerhub check` 会列出它们。其中上传目录可能含用户文件。每次请求选取当时的完整版本，多次请求跨越发布时刻可能分别读到前后两版。
- **版本保留**　再次生成时，`.powerhub-current` 指向 `.powerhub-versions/` 内的新版本，原顶层文件和旧版都会保留，长期运行会增加磁盘占用，可用 `powerhub check` 查看各工具的占用和旧版本数量。查看最新结果请用工作台或 `/view/`。旧报告若模板脚本与本机版本不一致，脚本会被 CSP 拦截。直接从磁盘打开不附带网关策略。
- **性能与平台**　最长连续负载为 10 分钟，未做数小时以上的运行或 EcoQoS 开关对照。报告列表耗时仍随数量增加，单独访问时约每 1000 份 0.25 秒。混合负载下 VirtualPlant 约 6% 的状态消息标记为跟不上实时，页面会显示该状态。第五轮版本在 Python 3.12 和 3.14 上通过全部测试，3.11 和 3.13 只测到第四轮版本。未验证其他操作系统或浏览器。缺少对应环境时，浏览器、Windows 和 LTspice 专项会跳过。
