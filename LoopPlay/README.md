# LoopPlay

纯前端、零构建、离线即用的「电力电子环路与波形交互游乐场」。所有曲线与声音均为**理论计算 / 数值仿真**，不是硬件实测。

- **当前状态**：已完成（自动化测试通过，未做硬件对比）
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 运行

直接双击 `web/index.html`（Chrome / Edge）。浏览器会拦截 `file://` 下的 ES Module 与 `fetch`，所以脚本用经典 `<script>` 加载，预设以内嵌脚本提供。也可用本地服务打开：

```powershell
python -m http.server 8000 --bind 127.0.0.1 --directory web
```

## 功能

- **环路工作台**：Buck、Boost、四开关 Buck-Boost、反激（可选光耦极点）、LLC（FHA）、自定义 S/Z 域传函；纯增益 / PI / Type II / Type III；Tustin 数字化与 0–3 拍延迟；一级或两级 LC 输入滤波器与 Middlebrook 告警。滑块、数值框（支持 `4.7u`、`10k`）或图上的绿色零极点手柄均可调参，四图同步刷新。
- **调参闯关**：四档难度，可填种子复现关卡。工况锁定，只能手调补偿器；提交后才显示各项是否达标，统计存于 `localStorage`。生成器内部只确认目标可达，不返回也不显示参考解。
- **听觉实验室**：CCM/DCM 电感电流、200 Hz–18 kHz Burst 啸叫（可扫频）、峰值电流模式倍周期分岔与斜坡补偿，均可导出 WAV。

## 目录

```text
web/index.html, web/css/     页面与样式
web/js/engine/               数值内核、拓扑、补偿器、环路分析、音频、闯关（不依赖 DOM）
web/js/config/               schema.js 参数表，levels.js 关卡，presets-data.js（自动生成）
web/js/ui/                   绘图、控件与三个视图
presets/*.json               9 个通用示例，预设的唯一数据源
tools/validate_models.py     独立 Python 数值校验
tools/sync_presets.py        presets/*.json → presets-data.js
tools/jsrunner.py            用 headless Chrome/Edge 执行真实 JS
tests/                       引擎测试与界面端到端测试
```

## 方案 JSON

```json
{
  "schema": "loopplay/1",
  "name": "示例",
  "topology": { "type": "buck", "params": { "Vin": 12, "Vout": 3.3, "Iout": 5, "L": 4.7e-6, "Co": 1.5e-4 } },
  "compensator": { "type": "type3", "form": "pz", "params": { "fi": 1200, "fz1": 4000, "fz2": 6000, "fp1": 250000, "fp2": 250000 } },
  "digital": { "enabled": false, "fs": 500000, "delay": 1 },
  "filter": { "enabled": false }
}
```

单位均为 SI，缺省字段取默认值，非法值会被拒绝；全部字段见 `web/js/config/schema.js`。`form` 可为 `pz`（零极点，Hz）或 `rc`（元件值）。个人方案用界面“导入 JSON”即可；要变成内置示例，放入 `presets/` 后运行 `python tools/sync_presets.py`。新增拓扑：在引擎中 `LP.topologies.register(id, fn)`，并在 `schema.js` 声明参数。

## 校验与测试

只需 Python 3.11+ 标准库和 Chrome/Edge（可用环境变量 `LOOPPLAY_BROWSER` 指定路径）。

```powershell
python tools/validate_models.py -v
```

```powershell
python -B -m unittest discover -s tests -v
```

校验脚本从电路方程、阻抗网络和 RK4 积分独立推导，与网页 JS 实际输出比对，阈值 0.1%。

## 模型边界

- 平均小信号模型只适用于 CCM 与远低于开关频率的频段；进入 DCM 会告警，但不切换模型。负载阶跃是线性小信号响应，不含占空比饱和与限流。
- 稳定结论取自闭环极点。数字环 Bode 采用 ZOH 连续等效，不含混叠，接近 fs/2 时以闭环极点为准；模拟延迟的极点与阶跃用三阶 Padé 近似。
- LLC 增益为 FHA，偏离谐振点越远误差越大；LLC 环路是准静态近似，不含拍频双极点；ZVS 判断是死区电荷估算。
- Middlebrook 比值小于 1 是充分条件，大于 1 不必然失稳。
- Burst 机械谐振是唯象模型。峰值电流模式是恒定参考的 Boost 映射（T/RC = 0.06），倍周期起点约在 D = 0.49，略早于 0.5。
