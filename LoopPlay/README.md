# LoopPlay

纯前端、零构建、离线即用的「电力电子环路与波形交互游乐场」。所有曲线与声音均为**理论计算 / 数值仿真**，不是硬件实测。

- **当前状态**：已完成（自动化测试通过，未做硬件对比）
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 运行

直接双击 `web/index.html`（Chrome / Edge）。浏览器会拦截 `file://` 下的 ES Module 与 `fetch`，所以脚本用经典 `<script>` 加载，预设以内嵌脚本提供。窗口宽度不超过 1000px 时改为单列，Bode 图（或声音波形）吸顶，拖动滑块时始终可见。也可用本地服务打开：

```powershell
python -m http.server 8000 --bind 127.0.0.1 --directory web
```

## 功能

- **环路工作台**：Buck、Boost、四开关 Buck-Boost、反激（可选光耦极点）、LLC（FHA）、自定义 S/Z 域传函；纯增益 / PI / Type II / Type III；Tustin 数字化与 0–3 拍延迟；一级或两级 LC 输入滤波器与 Middlebrook 告警。滑块、数值框（支持 `4.7u`、`10k`）或图上的绿色零极点手柄均可调参，四图同步刷新。“固定对比”把当前曲线留作虚线，并列出 fc / PM / GM / 阶跃峰值的前后变化，换方案后仍保留。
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

单位均为 SI，缺省字段取默认值（采样频率缺省时等于开关频率），非法值会被拒绝；数字延迟上限 20 拍，自定义传函上限 10 阶；全部字段见 `web/js/config/schema.js`。`form` 可为 `pz`（零极点，Hz）或 `rc`（元件值）。个人方案用界面“导入 JSON”即可；要变成内置示例，放入 `presets/` 后运行 `python tools/sync_presets.py`。新增拓扑：在引擎中 `LP.topologies.register(id, fn)`，并在 `schema.js` 声明参数。

## 校验与测试

只需 Python 3.11+ 标准库和 Chrome/Edge（可用环境变量 `LOOPPLAY_BROWSER` 指定路径）。

```powershell
python tools/validate_models.py -v
```

```powershell
python -B -m unittest discover -s tests -v
```

校验脚本从电路方程、阻抗网络和 RK4 积分独立推导，与网页 JS 实际输出比对，阈值 0.1%。数字环频响用混叠求和独立推导。测试另覆盖：全量程随机参数、GM 与真实失稳点逐一对照、README 演示数字、关卡可解性、真实页面操作流程、320–1200px 布局、每帧耗时。

## 三分钟演示

以下数字由引擎算出，并有测试核对；全部是理论计算。

1. **数字化的代价**：打开“同步 Buck · Type III”，点“固定对比”，再勾选“数字控制”（500 kHz、1 拍延迟，补偿器不变）。PM 66.0° → 40.5°，GM ∞ → 9.3 dB。把延迟调到 2 拍，PM 降到 23.3°、GM 4.8 dB。
2. **RHPZ 限制带宽**：打开“Boost · RHPZ 限制带宽”，此时 fc 2.5 kHz、PM 61.9°、GM 17.8 dB。把 fi 从 30 Hz 加到 300 Hz，环路失稳：RHPZ 抬高增益的同时继续降低相位。
3. **输入滤波器失稳**：打开“Buck · 输入滤波器不稳定演示”，环路不稳定；勾选 Rd-Cd 阻尼后，阻抗比 10.77 → 0.09，恢复稳定。

## 对外表述提醒

- **可以说**：这个工具覆盖平均小信号建模、Tustin 离散化、采样环路裕量、Middlebrook 判据和 LLC FHA，关键公式用独立推导的 Python 脚本互相核对，差异小于 0.1%。
- **如实说明分工**：代码在 AI 辅助下完成。只写自己确实做过、能当场推导或讲清楚的部分，不要写成“独立手写实现”。
- **不要说**：“实测 PM / GM”“硬件验证”“误差 0.1%”而不加限定。0.1% 是两套理论计算之间的差异，不是与实物的差异；本项目没有任何硬件数据。
- **被问到时要能答**：模型不含占空比饱和、限流、死区、量化、元件容差与温漂，也不切换 DCM；这里的裕量达标不代表实物达标，上板仍需用环路分析仪测量。
- **LLC**：环路为准静态近似，不要用它论证高带宽设计。

## 模型边界

- 平均小信号模型只适用于 CCM 与远低于开关频率的频段；进入 DCM 会告警，但不切换模型。负载阶跃是线性小信号响应，不含占空比饱和与限流。
- 稳定结论取自闭环极点。数字环 Bode 是采样时刻看到的 L(e^jωTs)（ZOH、分数拍延迟、混叠均精确计入，止于 fs/2），GM 与闭环极点出自同一模型；它与教科书的“连续对象 × ZOH × 延迟”近似在 fs/10 以上会有差别。采样频率超过 2 倍开关频率时会提示，因为实际 PWM 每周期最多更新两次占空比。模拟延迟的极点与阶跃用三阶 Padé 近似，延迟与穿越角频率之积超过约 3 时不再准确。
- 稳定环路的 PM 取各穿越点到最近一条 −180°（含 −540° 等）的最小距离；环路在直流、fs/2 处恰为负实数时同样计入 GM。
- 条件稳定时 GM 有两个方向：主值是增益还能升高多少，附注是还能降低多少；闯关按两者中较小的判定。
- LLC 增益为 FHA，偏离谐振点越远误差越大；LLC 环路是准静态近似，不含拍频双极点；ZVS 判断是死区电荷估算。
- Middlebrook 比值小于 1 是充分条件，大于 1 不必然失稳。
- Burst 机械谐振是唯象模型。峰值电流模式是恒定参考的 Boost 映射（T/RC = 0.06），倍周期起点约在 D = 0.49，略早于 0.5。
