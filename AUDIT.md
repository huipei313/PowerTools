# PowerTools 总排查建档与发布计划（AUDIT.md）

> 审计日期：2026-12-27（Round 2 复核更新） | 范围：7 个通用子项目（未修改任何代码、测试或 README）
> 远端仓库：`https://github.com/huipei313/PowerTools`（已发布，**勿重建**；当前无根目录 `LICENSE`，`description` 为空）

## 1. 七大子项目状态总览（Round 2 最新）

| 子项目 | 建档路径 | 实跑 `uv run pytest` | Round 1 收口 | 待修 P0 | 待修 P1（含未收口 R1） | 待修 P2（含根 README） | 当前状态 |
|---|---|---|---|---:|---:|---:|---|
| `BOMGuard` | [BOMGuard/AUDIT.md](BOMGuard/AUDIT.md) | **418 passed** (10.89s) | 代码已修（含真实 `.epro2` 验证），缺复选框与根 README | 0 | 2 | 1 | R2 新发现 `PAD_NET` 墓碑行残留与后缀排阻误判 |
| `VirtualPlant` | [VirtualPlant/AUDIT.md](VirtualPlant/AUDIT.md) | **198 passed** (53.09s) | 2 项已修，3 项未完/部分（`VP-P1-05` 并入 `VP-R2-P1-03`） | 0 | 5 | 2 | 待修同步/CSV 公式/`points<0`/JS 空值/`wait_closed` |
| `SpiceLab` | [SpiceLab/AUDIT.md](SpiceLab/AUDIT.md) | **164 passed** (65.33s) | 15/18 `[x]`（3 项不成立/不适用；根 README 已更） | 0 | 1 | 0 | R2 新发现 UTF-16-LE 嵌套依赖漏拷 |
| `LoopPlay` | [LoopPlay/AUDIT.md](LoopPlay/AUDIT.md) | **36 passed, 137 subtests** (55.78s) | 3 项已修，3 项部分修复 | 0 | 4 | 2 | 待修 `audio-view` 异常、`pcm.system` `det`、`bridge`、`restoreStats` |
| `DebugER` | [DebugER/AUDIT.md](DebugER/AUDIT.md) | **122 passed** (10.29s) | 19/21 `[x]`（仅剩根 README） | 0 | 0 | 2 | 无新增 P0/P1；仅剩根 README 与 1 项低风险 P2 |
| `BenchLog` | [BenchLog/AUDIT.md](BenchLog/AUDIT.md) | **221 passed** (38.48s) | 26/26 `[x]`（含根 README 已更） | 0 | 1 | 1 | R2 新发现 `_disposition_params()` 反斜杠与无引号缺陷 |
| `RadarFlow` | [RadarFlow/AUDIT.md](RadarFlow/AUDIT.md) | **204 passed** (4.15s) | 25/27 `[x]`（仅剩根 README） | **1** | 0 | 2 | **R2 新发现 P0：`secrets.py` JSON 凭据与 `token` 漏检绕过** |

> 合计：7 个子项目自动化测试当前全部通过（**1,363 passed + 137 subtests**，`EXIT=0`）。Round 2 复核后剩余待修：**P0 × 1、P1 × 13（其中 Round 2 新增 8 项，Round 1 部分/未收口 5 项）、P2 × 10（含 5 处根 `README.md` 测试数滞后）**。

### 1.1 CC 剩余限额优先修理顺序（先修 P0，再修高价值 P1）

1. **[P0] `RFL-R2-P0-01`**：`RadarFlow/src/radarflow/secrets.py#L14,L38-L39` — JSON 双引号 `password`/`secret`/`pwd`、`token` 及纯字母 `password:` 全部绕过脱敏。
2. **[P1] `BG-R2-P1-01`**：`BOMGuard/src/bomguard/adapters/epro2.py#L114-L125` — `.epru` 删除 `PAD_NET` 墓碑行产生僵尸残留。
3. **[P1] `BG-R2-P1-02`**：`BOMGuard/src/bomguard/packages.py#L14-L16` — 后缀排阻/排容 `0603x4` / `0402X4` / `RN_0603x4` 漏拦。
4. **[P1] `BLG-R2-P1-01`**：`BenchLog/src/benchlog/server.py#L64-L66` — `_disposition_params()` 转义反斜杠与无引号参数缺陷。
5. **[P1] `SL-R2-P1-01`**：`SpiceLab/src/spicelab/netlist.py#L309-L315` — UTF-16-LE `.inc`/`.lib` 嵌套依赖静默漏拷。
6. **[P1] `VirtualPlant` 未收口与新增**：`VP-P1-02`（CSV 首行公式注入、`wave(..., points=-10)`）、`VP-R2-P1-01`（`app.js` 空值 `TypeError`）、`VP-R2-P1-02`（`records.js` `t1 === t0` `NaN`）、`VP-R2-P1-03`（`vofa.py`/`scpi.py` `wait_closed()`）、`VP-P1-01`（`record.wave` 同步读盘）。
7. **[P1] `LoopPlay` 未收口与新增**：`LP-R2-P1-01`（`audio-view.js` 异常保护与 `seq[15]`）、`LP-P1-02`（`pcm.system` `det` 保护）、`LP-P1-03`（`bridge` 校验）、`LP-P1-05`（`constructor`/`prototype` 过滤）。
8. **[P2 收尾]**：统一更新根 `README.md` 剩余 5 个项目测试数（`VirtualPlant 198`、`BOMGuard 418` + 已用真实 `.epro2` 验证、`LoopPlay 36 passed + 137 subtests`、`DebugER 122`、`RadarFlow 204`）并补齐根 `LICENSE`。

> 备注：Round 1 中 `BOMGuard`/`VirtualPlant`/`LoopPlay` 的 `AUDIT.md` 复选框尚未由 CC 勾选，本轮核验结论均已记录于各子项目 `AUDIT.md` 第 5 节。

## 2. 仓库级发布阻断项（`huipei313/PowerTools`）

1. **缺少根 `LICENSE` 文件**：GitHub 仓库显示 `license=NONE`，建议补齐 MIT（全部 7 个子项目均为原创且无 GPL 传染代码）。
2. **仓库 `description` 为空**：发布收尾时建议补充简洁中文/英文介绍。
3. **根 `README.md` 部分测试数过时**：`SpiceLab (164)` 与 `BenchLog (221)` 已同步；尚余 `VirtualPlant (124→198)`、`BOMGuard (182→418 + 真实 .epro2 说明)`、`LoopPlay (36+20→36 passed, 137 subtests)`、`DebugER (67→122)`、`RadarFlow (130→204)` 待整体收尾时一次性校准。
4. **本地缓存与测试临时目录严禁入库**：`BOMGuard/.uv-cache/`、`BOMGuard/.pytest_tmp/`、`DebugER/.pytest_tmp/`（含 Chrome 扩展第三方邮箱 `hilongjw@gmail.com`）、`SpiceLab/.tmp/`、`*/out/`、`*/output/`、`*/.venv/` 均已由 `.gitignore` 覆盖，提交前严禁 `git add -f`。
5. **真实外部 `.epro2` 样本隔离**：本次验证 `BOMGuard` 使用了外部只读真实 `.epro2` 文件，严禁复制进本仓库；回归夹具须采用最小脱敏合成样本。

## 3. 借鉴源仓、许可证与隐私汇总

- **外部上游代码引用**：7 个子项目均为原创实现，**无外部上游源代码借用**，无外部 CDN，零前端构建依赖。
- **第三方依赖**：仅 Python 标准库、PyYAML（MIT）、openpyxl（MIT，BOMGuard）、websockets（BSD-3-Clause，VirtualPlant）。
- **隐私检查**：已追踪源码与文档未发现个人姓名、邮箱、电话或硬编码令牌。注意 `RadarFlow` 生成的本地计划 JSON 会含绝对路径（`out/` 已忽略）；`SpiceLab/src/spicelab/runner.py#L21` 含默认盘符路径 `D:\LTspice\LTspice.exe` 作为可选探测回退。

## 4. 待 CC 全部修完后的分项目时间线提交推送顺序

> 按指令：**当前不提交、不推送**；待 CC 按各子项目 `AUDIT.md` 修理并复跑通过后，按以下顺序逐项目独立 `git add <SubProject>` → `git commit` → `git push`（避免混提交）：

1. `BOMGuard`（提交 `BOMGuard/` + `BOMGuard/AUDIT.md`，推送）
2. `VirtualPlant`（提交 `VirtualPlant/` + `VirtualPlant/AUDIT.md`，推送）
3. `SpiceLab`（提交 `SpiceLab/` + `SpiceLab/AUDIT.md`，推送）
4. `LoopPlay`（提交 `LoopPlay/` + `LoopPlay/AUDIT.md`，推送）
5. `DebugER`（提交 `DebugER/` + `DebugER/AUDIT.md`，推送）
6. `BenchLog`（提交 `BenchLog/` + `BenchLog/AUDIT.md`，推送）
7. `RadarFlow`（提交 `RadarFlow/` + `RadarFlow/AUDIT.md`，推送）
8. 根目录收尾（补充 `LICENSE`、更新根 `README.md` 测试数、更新总 `AUDIT.md`，独立提交推送）

## 5. 电源项目排查建档说明

为遵守 `CLAUDE.md` 的仓库隔离原则（不向 `huipei313/PowerTools` 混入私人学习目录路径，也不写入/修改原学习目录），6 个电源项目与 8 个 GitHub 仓库的独立排查报告保存在会话 Artifact `AUDIT_POWER_PROJECTS.md` 中。
