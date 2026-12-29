# VirtualPlant

通用嵌入式与电力电子「虚拟靶机」框架：被控对象、故障、协议和网页控制台互相独立，换对象只改 YAML，不改引擎。每次调参自动存档，可叠加对比。

> **所有数据均为虚拟仿真，不是硬件实测。** 界面、CSV、`*IDN?` 和 JSON-RPC 描述中都有标注。

- **当前状态**：已完成（v0.1.0）
- **任务说明**：[PROMPT.md](PROMPT.md) · **全局规范**：[../CLAUDE.md](../CLAUDE.md)
- **配置规范**：[docs/CONFIG.md](docs/CONFIG.md) · **协议与插件**：[docs/PROTOCOLS.md](docs/PROTOCOLS.md) · **远程联调**：[docs/TAILSCALE.md](docs/TAILSCALE.md)

## 快速启动

需要 Python 3.11+ 与 `uv`。以下命令都在本目录运行。

```powershell
uv sync
```

```powershell
uv run virtualplant serve
```

浏览器打开 <http://127.0.0.1:8765/>，点右上角“输出：关”开启输出，即可看到波形。页面必须经由该服务访问，双击 `index.html` 只会显示启动提示。

其他命令：

```powershell
uv run virtualplant list
```

```powershell
uv run virtualplant serve --preset dc_motor_pid
```

```powershell
uv run virtualplant run buck_sync --time 0.02 --fault load_step@0.01 --out "$env:TEMP\buck.csv"
```

## 使用前请注意

- **不是实测**：波形、指标、CSV 和存档都来自简化模型。写进报告或简历时要写“仿真”，不能写成硬件测试结果。
- **参数不能直接上板**：增益按连续域和实际物理量计算。固件若每次中断直接累加误差，要用 `ki*Ts`；使用 ADC 码值或定时器计数时还要另乘系数。点“导出参数”得到的文本已列出换算和提醒。
- **慢放影响脚本**：开关电源预设按 1/50 慢放，脚本中的等待时间要放大 50 倍。用 `SYST:TIME:SCAL?` 可查询倍率。
- **改动会丢失**：切换预设或重启服务后，参数恢复默认。需要保留时先“立即存档”或“导出参数”。
- **改开关频率要重新整定**：控制环每个开关周期执行一次。`buck_sync` 降到约 50 kHz 时默认增益会振荡，把电流环 Kp 从 0.08 减到 0.05 即可恢复稳定。
- **插件会执行代码**：预设和 `server.yaml` 可以加载 `.py` 与 C 源码，只运行可信来源的配置。
- **没有密码**：默认只允许本机访问，开放远程访问前请读 [docs/TAILSCALE.md](docs/TAILSCALE.md)。

网页顶部的“提醒”栏会按当前状态显示其中几条。

## 内置预设

| 预设 | 内容 | 默认时间倍率 |
|---|---|---|
| `buck_sync` | 同步 Buck：电压 / 电流双环，负载阶跃，过流 / 过压 / 欠压保护 | 0.02 |
| `rlc_second_order` | 串联 RLC：开环看振荡，闭环用 PID 抑制 | 0.1 |
| `dc_motor_pid` | 直流电机转速 PID：堵转、测速断线等故障 | 1 |
| `four_switch_buckboost` | 四开关 Buck-Boost 模板：Buck / Boost 区间连续切换，过流自动重试 | 0.02 |

数值均为通用教学取值，不对应任何具体板卡。

**时间倍率**：纯 Python 无法实时计算 100 kHz 开关波形，因此开关电源预设按 1/50 慢放。波形时间轴始终是仿真时间；SCPI 心跳使用真实时间。算力不足时页面会显示实际倍率。

## 默认端口

| 协议 | 地址 | 说明 |
|---|---|---|
| 网页控制台 / JSON-RPC | `http://127.0.0.1:8765/`，`/ws` | 调参、故障、预设切换、波形订阅 |
| VOFA+ JustFloat | TCP `1347` | VOFA+ 选“TCP 客户端”；可上行发送 `参数=数值` |
| VOFA+ FireWater | UDP `1346` | 向该端口发任意内容后开始推流 |
| SCPI | TCP `5025` | 命令见 [config/scpi_map.yaml](config/scpi_map.yaml) |

端口、开关和格式都在 [config/server.yaml](config/server.yaml) 中修改。默认只允许本机访问；各协议没有密码，远程使用前请读 [docs/TAILSCALE.md](docs/TAILSCALE.md)。

## 调参存档与对比

开启输出、注入故障或修改参数后，会自动保存当时的**参数、波形和指标**（过冲、下冲、稳定时间、纹波等）。推荐做法：

1. 开启输出，点“负载阶跃”，让负载周期性变化。
2. 修改 Kp、Ki。每次修改后都会以**下一次负载阶跃**为零点存一条记录，因此各次波形可以直接叠加。
3. 在“调参存档”中各选一条作为 A 和 B，点“对比 A / B”查看波形叠加、指标变化和参数差异。
4. 点“恢复”可把参数退回那条记录；点“保留”可写备注，避免被自动清理。

工况不同（预设、触发事件、生效故障、是否跳闸）时，对比窗口会给出提示。存档在 `out/records/`，不进入 Git；自动存档只保留最近 50 条，开关电源预设每条最多约 1 MB。

也可以在命令行做可复现的对比：

```powershell
uv run virtualplant run buck_sync --time 0.012 --fault load_step@0.008 --set kp_v=5 --record "Kp 5"
```

```powershell
uv run virtualplant run buck_sync --time 0.012 --fault load_step@0.008 --set kp_v=2 --record "Kp 2"
```

```powershell
uv run virtualplant records
```

再用列出的编号运行 `uv run virtualplant compare 编号A 编号B`。

## 实验室脚本：负载调整率

先启动服务，再运行示例脚本。它只用标准库，通过 SCPI 依次加载、等待稳定、读数并写出 CSV：

```powershell
uv run python examples/scripts/load_regulation.py --out out/load_regulation.csv
```

- `MEAS:VOLT?`、`MEAS:CURR?` 返回 20 ms（真实时间）的平均值，与万用表相近；瞬时波形请看示波器或 VOFA+。
- `MEAS:CURR?` 是输出电流。`CURR` 设定限流值，只有 `buck_sync` 支持；`LOAD:CURR`、`LOAD:RES`、`LOAD:TORQ` 只在有对应负载的预设中可用，否则返回 `-241`。
- 未实现 `*ESR?`、`*STB?`、`MEAS:POW?`，会在错误队列写入 `-113`。查询出错时没有应答，客户端请设置读超时。
- 接真实仪器前，先核对它的命令手册、量程和限流。脚本在正常结束或测试中止时会发送 `OUTP OFF`，但不能代替硬件急停。

## 五分钟演示

1. 打开 `buck_sync`，先指出页面顶部的“虚拟仿真 · 非硬件实测”，再开启输出，展示软启动和电感纹波。
2. 点“负载阶跃 +3 A”，说明电压跌落和恢复过程。
3. 把电压环 Kp 从 5 改为 2，等新存档出现，与改动前的一条做“对比 A / B”。仿真中下冲约从 9% 增大到 15%，恢复过程也从单调变为有过冲。
4. 点“全部清除”，再点“突发过载 +12 A”，展示过流保护锁存，然后清除保护、恢复输出。
5. 切换到四开关预设，按下一节演示反馈断线。
6. 收尾时说明模型边界：没有死区、磁饱和、计算延时和 EMI，下一步应在硬件上验证。

## 演示：反馈断线

1. 选择“通用四开关 Buck-Boost 模板”，开启输出，等电压稳定到 20 V。
2. 点击“电压采样断线”。反馈读数变 0，控制环把输出推高，独立的保护采样触发过压保护并锁存。
3. 点“全部清除”，再点“清除保护”，重新开启输出。

## 示波器操作

滚轮缩放时基；停止采集后可拖动平移；空格键停止 / 继续采集。打开光标后，测量表只统计 A、B 之间的数据。双击参数名恢复默认值。

## 目录结构

```text
VirtualPlant/
├── config/               # server.yaml（协议与端口）、scpi_map.yaml（SCPI 映射）
├── presets/              # 对象预设，新增 YAML 即可被识别
├── src/virtualplant/
│   ├── engine/           # 仿真核心：预设校验、控制器、保护、故障（不含任何具体对象）
│   ├── plants/           # 内置 Python 对象与 C 共享库加载器
│   ├── protocols/        # VOFA+、SCPI、JSON-RPC、网页服务与插件基类
│   ├── records.py        # 调参存档、指标与对比
│   ├── export.py         # 参数导出与移植提醒
│   ├── hub.py            # 协议访问引擎的唯一入口
│   ├── app.py / cli.py   # 装配与命令行
│   └── plugins.py        # 插件解析
├── web/                  # 零构建、纯离线控制台
├── examples/             # C 对象插件、协议插件、SCPI 实验脚本示例
├── docs/                 # 配置、协议、远程联调文档
└── tests/                # pytest
```

## C 对象插件

需要 `gcc`。加载时自动编译到 `$env:TEMP`，退出时删除，源码目录不留产物。

```powershell
uv run virtualplant --presets examples/c_plugin serve --preset thermal_c
```

## 测试

```powershell
uv run pytest
```

覆盖引擎与理论值对照、全部故障、SCPI 与心跳关断、VOFA+ 编码、JSON-RPC 调参、存档对比、参数导出、实验脚本、插件加载。网页端到端测试使用本机 Edge / Chrome 无头模式，没有浏览器时跳过；没有 `gcc` 时跳过 C 插件测试。

## 模型边界

- 对象是控制与协议联调用的简化模型：不含磁饱和、死区、反向恢复、温升和 EMI，不能代替 SPICE 仿真或硬件测试。
- 开关电源按电感电流连续（同步整流）建模，允许负电流。
- VOFA+ 推流默认抽取到 1000 帧/秒，高频纹波请在网页示波器中观察。
