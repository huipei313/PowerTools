# SpiceLab — Claude Code 构建任务书

请先阅读 `../CLAUDE.md`，严格遵守 **LTspice 批处理规范**（复制 `.cir` 到 `$env:TEMP` 独立目录跑 `D:\LTspice\LTspice.exe -b`，提取 `.log` 后自动删除大体积 `.raw`/`.op.raw`/`.db`，瞬态仿真串行调度，严禁污染源目录或仓库）。

## 目标

在当前目录 `D:\PowerTools\SpiceLab\` 构建一个不限电路拓扑的通用 LTspice 自动化实验与参数寻优框架（LTspice 路径通过配置/CLI 参数可配，默认 `D:\LTspice\LTspice.exe`）。

## 必须实现的功能

### 1. 配置驱动与安全调度引擎
- 输入：任意 `.cir` 网表 + `experiment.yaml`（指定待扫 `.param` 参数、容差/范围、需从 `.log` 解析的 `.meas` 指标、Pass/Fail 判定条件与优化目标）。
- 自动识别 `.tran` 与 `.ac` 分析类型：瞬态网表严格串行执行防线程争抢，AC 网表支持受控并发。
- 健壮解析 LTspice `.log` 中的 `.meas` 结果（兼容科学计数法、dB/deg 复数格式、FAILED 标记与超时/不收敛处理）。
- 提取完成立即清理 `.raw`、`.op.raw`、`.db` 等大文件（可选保留失败样本的 `.log` 供排错）。

### 2. 内置 4 种通用实验模式
1. `grid`：一维 / 二维参数网格扫描，自动生成纯离线交互式 HTML 热力图（按 Pass/Fail 阈值标注安全边界/临界区/失效区）。
2. `mc`：蒙特卡洛（正态/均匀容差与温度变量）与最坏角（Worst-Case Corner）分析，输出统计直方图、分位值与良率。
3. `ablation`：控制变量消融实验（逐一开启/关闭指定的寄生参数或非理想项），定量排序并展示每个因素对目标指标的影响贡献。
4. `optimize`：自动参数寻优（随机/Latin-Hypercube + 局部精细搜索或 Nelder-Mead/坐标搜索等纯 Python 可靠实现），支持约束条件，并可将最优解**自动吸附（snap）到 E24 / E96 标准电阻电容值并复跑验证**。

### 3. 纯离线交互式 HTML 报告
- 零构建、零外部 CDN（原生 HTML/CSS/JS + Canvas/SVG），明确标注“仿真结果”，支持悬停数值提示、表格排序与 CSV 导出。

## 验收与交付

1. 在 `examples/` 提供 2 个通用开箱即用示例：
   - 示例 1：通用二阶滤波器 / RC 网络 AC 响应与参数寻优（含 E24/E96 吸附复跑）
   - 示例 2：通用同步或异步 Buck 简化瞬态网表扫参与消融
2. **实际调用本机 `D:\LTspice\LTspice.exe`** 跑通全部 4 种模式（`grid`、`mc`、`ablation`、`optimize`）并生成演示 HTML 报告（报告不提交或仅留轻量示例说明，若输出放 `out/` 注意 `.gitignore`）。
3. 编写并跑通 `pytest`（至少覆盖网表改写、`.log` 解析、E24/E96 吸附、4 种模式核心逻辑与临时目录清理）。
4. 更新本目录 `README.md` 与 `../README.md` 中的项目状态。
