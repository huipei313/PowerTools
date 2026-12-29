# BOMGuard 排查建档（AUDIT.md）

> 审计日期：2026-12-27 | 审计方式：只读代码审查 + 实跑回归测试 + **真实 EasyEDA Pro `.epro2` 工程只读实测**（未修改任何源码或测试）
> 目标：供 CC 逐条复现、判断并修复后勾选跟踪。

## 1. 当前工作区快照

- **Git 差异**：16 个已修改文件（`+489 / -168`），另有新增未跟踪文件 `tests/test_regressions.py`。
- **实跑验证**：
  - `uv run pytest -q --tb=short`：**352 passed in 9.44s**（`EXIT=0`）。
  - **真实工程验证（重大发现）**：用 `uv run bomguard check` 对一份真实的立创 EDA Pro 导出工程（`Zeruns-Buck-Boost-V1.epro2`，只读）实测，暴露出 **2 个全新 P0** 与 **1 个 P1**（见下表）。
- **上一轮 5 类 P0 修复核验（已落实到磁盘）**：
  - 表格适配器单位缩放与严格 CSV 引号报错：`src/bomguard/adapters/tabular.py`。
  - R1 类别不符/歧义/未归类前缀核查：`src/bomguard/rules/value_match.py`。
  - R3 保守额定值与保险丝对地电压：`src/bomguard/rules/derating.py`。
  - R4 封装尺寸重命名识别与标称值归一化：`src/bomguard/rules/diff.py`。
  - `.epro2` 解压体积上限保护：`src/bomguard/adapters/epro2.py#L220-L221`（存在流式加固空间见 `BG-P1-02`）。

## 2. 问题总览

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `BG-P0-01` | P0 | 待CC复现修理 | `src/bomguard/adapters/epro2.py#L114-L116,L250-L259` | **真实 `.epro2` 全部 PCB `PAD_NET` 匹配失败**（`id` 为 JSON 数组字符串），R3 网络降额完全失效（**已实测复现**） |
| `BG-P0-02` | P0 | 待CC复现修理 | `src/bomguard/adapters/epro2.py#L165-L166` | **真实 `.epro2` PCB `COMPONENT` 属性字段为 `attrs` 而非 `attributes`**，导致器件属性/位号大面积丢失（**已实测复现**） |
| `BG-P1-01` | P1 | 待CC复现修理 | `src/bomguard/adapters/epro2.py#L247-L260` | 多板卡 `.epro2`（`BOARD:3 / SCH:3 / PCB:3`）扁平合并，引发大量 R2 位号重复误报（**已实测复现**） |
| `BG-P1-02` | P1 | 待CC复现修理 | `src/bomguard/adapters/epro2.py#L220-L221` | Zip 炸弹防护信任 ZIP 头声明的 `info.file_size`，未做流式解压字节上限控制 |
| `BG-P1-03` | P1 | 待CC复现修理 | `src/bomguard/adapters/tabular.py#L161-L164` | `split_designators()` 不展开省略前缀区间（如 `R1-10`、`C1~4`），导致数量核对误报与规则漏检 |
| `BG-P2-01` | P2 | 待CC复现修理 | `README.md`, `../README.md#L10` | 根 README 仍写 `182 项测试通过`（实跑 `352 passed`）；本地 `.uv-cache/`、`.pytest_tmp/` 需确保不提交 |

## 3. 问题详情（供 CC 逐条复现修理）

### BG-P0-01：真实 `.epro2` 的 `PAD_NET` 记录 100% 匹配失败，导致 R3 网络降额失效
- **级别**：P0 | **状态**：待CC复现修理
- **地址**：`src/bomguard/adapters/epro2.py#L114-L116`、`src/bomguard/adapters/epro2.py#L250-L259`
- **根因**：真实立创 EDA Pro `.epru` 中 `PAD_NET` 行格式为：
  ```json
  {"type":"PAD_NET","ticket":4875,"id":"[\"PAD_NET\",\"e5\",\"A1\",\"e1\"]"}||{"partitionId":"","padNet":"VIN-","padLen":0}|
  ```
  所属器件 ID `"e5"` 编码在 `header["id"]` 的 JSON 数组第 2 项中，而 `payload` 内不含 `padNum`/`padId`。当前代码在 `_store()` 用 `payload.get("padNum")` 去重（实际都为空），在 `load_epro2()` 又用原始 `row_id` 字符串去查 `by_id`（键为 `"e5"`），导致 **100% 焊盘网络无法归属到器件**。
- **最小复现**（已对真实工程只读实测）：
  运行 `uv run bomguard check <real.epro2>`，输出：
  - `提示：没有读到焊盘网络（PAD_NET），R3 只能使用 rails.yaml 中按位号声明的数据`
  - `提示：1069 条焊盘网络找不到所属器件`
- **修复方向**：在解析 `PAD_NET` 时，若 `header["id"]` 是形如 `["PAD_NET", "<compId>", "<padNum>", "<padId>"]` 的 JSON 数组字符串，解析出 `comp_id` 作为归属键与 `by_id` 关联（并保留 `padNum`/`padId` 作为 `_store()` 去重键），同时兼容原有合成夹具格式并补充真实格式单测。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BG-P0-02：真实 `.epro2` PCB `COMPONENT` 属性字段名为 `attrs` 而非 `attributes`
- **级别**：P0 | **状态**：待CC复现修理
- **地址**：`src/bomguard/adapters/epro2.py#L165-L166`
- **根因**：真实 `.epru` 的 PCB `COMPONENT` 载荷为：
  ```json
  {"type":"COMPONENT","ticket":4897,"id":"e6"}||{"partitionId":"","groupId":0,"layerId":1,"x":1800,"y":-190,"angle":-90,"attrs":{"Value":"1K","Unique ID":"gge4",...}}|
  ```
  当前代码仅读取 `payload.get("attributes")`，未读取 `payload.get("attrs")`，导致 PCB 中直接内嵌的器件属性、位号和封装关联被丢弃。
- **最小复现**（已对真实工程只读实测）：
  `uv run bomguard check <real.epro2>` 报 `提示：246 个图元没有位号（图框、电源符号等），未计入器件`（其中混入真实 PCB 器件）。
- **修复方向**：合并读取 `payload.get("attrs")` 与 `payload.get("attributes")`（均做 `isinstance(..., dict)` 判断），并检查真实 `.epru` 中 `SCH_PAGE` 的 `COMPONENT` / `ATTR` 字段名是否也有差异，补充真实样本脱敏夹具测试。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BG-P1-01：多板卡 `.epro2` 工程扁平合并导致大量 R2 位号重复误报
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/bomguard/adapters/epro2.py#L247-L260`
- **根因**：真实 `.epro2` 工程可包含多块板卡（实测工程含 `BOARD: 3, SCH: 3, SCH_PAGE: 9, PCB: 3`，如电源板与面板）。当前代码将全部 `SCH_PAGE` 扁平追加进同一个 `schematic` 列表，导致各板卡各自独立的 `C1`–`C14`、`R1`–`R48` 全部被误报为 `[红] R2 C1：位号重复出现 3 次`。
- **最小复现**（已对真实工程只读实测）：
  `uv run bomguard check <real.epro2>` 输出大量 `[红] R2 C1~C14：位号重复出现 2/3 次` 及交叉串板的 R1 阻容不一致。
- **修复方向**：读取 `BOARD`/`SCH`/`PCB` 文档映射关系（按板分组），增加 `--board <名称或UUID>` CLI 参数；未指定且存在多板时，按板分别校验或输出清晰警告要求指定板卡，避免跨板串扰。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BG-P1-02：`.epro2` Zip 炸弹防护信任 ZIP 头声明大小
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/bomguard/adapters/epro2.py#L220-L221`
- **根因**：`if sum(info.file_size for info in streams + manifests) > _MAX_BYTES:` 仅信任 ZIP 中央目录头部的 `file_size`，恶意构造的 ZIP 可伪造极小 `file_size` 绕过检查并在 `archive.read(info)` 时耗尽内存。
- **最小复现**：构造伪造 `file_size=10` 但实际解压流为数百 MB 的测试 ZIP（勿在磁盘落盘）。
- **修复方向**：改用 `with archive.open(info) as f:` 分块读取（如每块 1 MiB）并实时累计真实解压字节数，超限立即抛出 `BomGuardError`。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BG-P1-03：`split_designators()` 未展开省略前缀的位号区间（如 `R1-10`）
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/bomguard/adapters/tabular.py#L161-L164`
- **根因**：正则 `([A-Za-z]+)(\d+)[-~]([A-Za-z]+)(\d+)` 要求连字符两侧均带字母前缀（`R1-R10`），不识别常见 BOM 简写 `R1-10`、`C1~4`。
- **最小复现**：调用 `split_designators("R1-10")`，返回 `["R1-10"]` 而非 `["R1", "R2", ..., "R10"]`（同时触发数量不一致警告）。
- **修复方向**：增加 `([A-Za-z]+)(\d+)[-~](\d+)` 分支（确认后数 `>=` 前数且跨度 `< _MAX_RANGE`，保留前导零宽度），注意避免误拆器件型号（如确保只在位号列调用且不匹配 `U1-2` 若含特殊子单元语义需谨慎评估）。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BG-P2-01：根 README 测试数过时及本地缓存目录提醒
- **级别**：P2 | **状态**：待CC复现修理
- **地址**：`README.md`、`../README.md#L10`
- **根因**：根 README 仍写 `182 项测试通过`，当前实跑 `352 passed`；同时 `.epro2` 实测后需同步更新“未用真实工程验证”的描述。本地存在 `.uv-cache/` 与 `.pytest_tmp/`，已由 `.gitignore` 忽略。
- **修复方向**：待真实 `.epro2` 问题修复并重测通过后，同步更新根与子项目 README。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

## 4. 借鉴源仓、许可证、版权与隐私核查

- **借鉴源仓 / 第三方依赖**：无外部上游代码仓库引用；依赖精简（PyYAML、openpyxl）；HTML 报告为单文件纯离线原生实现，**零外部 CDN**。
- **版权与隐私**：
  - 仓库内测试夹具均为合成 BOM，不含外部真实工程或厂商受版权保护文档。
  - 已追踪文件未发现个人姓名、邮箱、电话或令牌。
  - **注意**：排查时使用了外部只读真实 `.epro2` 样本做黑盒验证，**严禁将该真实 `.epro2` 样本复制或提交进 `BOMGuard` / `PowerTools` 仓库**（应构造最小脱敏合成夹具做回归测试）。
  - **注意**：`D:\PowerTools` 根目录目前缺少 `LICENSE` 文件，需在整体发布前补齐。

## 5. Round 2 复核与新增排查（2026-12-27）

- **最新实跑**：`uv run pytest -q --tb=short`：**418 passed in 10.89s**（`EXIT=0`；新增 `packages.py`、`examples/`、`tests/test_epro2_real_format.py`、`tests/test_scenarios.py`）。
- **Round 1 核验（CC 已修改代码但尚未勾选本文件第 3 节复选框）**：
  - `BG-P0-01`（真实 `PAD_NET`）、`BG-P0-02`（PCB `attrs`）、`BG-P1-01`（多板 `--board`）：均**已修复并经真实 `.epro2` 工程实跑验证**（分别指定 `--board "V2-电源板"` 与 `--board "V2-面板"`，均零 PAD_NET 报错、零跨板位号重复误报）。
  - `BG-P1-02`（流式 zip 字节上限）：**已修复**。
  - `BG-P1-03`（`split_designators` 省略前缀区间）：**已修复**（`src/bomguard/adapters/tabular.py#L186-L191` 仅在 `len(full) == quantity` 时展开，避免误拆子单元如 `R1-4`）。
  - `BG-P2-01`（根 `../README.md#L10` 测试数 `182` 与“未用真实工程验证”文案）：**仍待更新**（应改为 `418` 并更新验证口径）。

| 编号 | 级别 | 状态 | 文件与行号 | 摘要 |
|---|---|---|---|---|
| `BG-R2-P1-01` | P1 | 待CC复现修理 | `src/bomguard/adapters/epro2.py#L114-L125` | `_store()` 仅在 `isinstance(payload, dict)` 时解析 `PAD_NET` 的 `header["id"]` JSON 数组，删除行（`payload` 为 `None` / `|||`）无法覆盖创建记录，产生僵尸 `PAD_NET`（**已实测复现**） |
| `BG-R2-P1-02` | P1 | 待CC复现修理 | `src/bomguard/packages.py#L14-L16` | 排阻/排容过滤正则漏拦后缀写法 `0603x4` / `0402X4` / `RN_0603x4`（**已实测复现**） |

### BG-R2-P1-01：`.epru` 删除 `PAD_NET` 墓碑行产生僵尸残留
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/bomguard/adapters/epro2.py#L114-L125`
- **根因**：`_store()` 仅在 `isinstance(payload, dict)` 时解析 `header["id"]` 的 JSON 数组（如 `["PAD_NET","e5","A1","e1"]` -> `("PAD_NET","e5","A1","e1")`）。当 EasyEDA Pro 在追加式 `.epru` 日志中删除 `PAD_NET` 时，墓碑行 `payload` 为 `None`（`|||`），`key` 保持为原始 JSON 字符串，无法覆盖之前的创建记录，已删焊盘网络仍残留。
- **最小复现**（已实测）：向 `_Reader()` 依次喂入同一 `PAD_NET` 的创建行（ticket 2）与删除行 `|||`（ticket 3），`rows("PAD_NET")` 仍返回 `[('e5', {'padNet': 'VIN+'})]`（期望 `[]`）。
- **修复方向**：在 `if payload is None:` 分支之前先对 `PAD_NET` 统一解析 `header["id"]` JSON 数组生成规范 `key`，确保删除行与创建行命中同一键。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`

### BG-R2-P1-02：`packages.py` 漏拦后缀排阻/排容封装尺寸
- **级别**：P1 | **状态**：待CC复现修理
- **地址**：`src/bomguard/packages.py#L14-L16`
- **根因**：`re.search(r"array|排阻|排容|\dx\d{4}", text, re.I)` 仅拦截前置数量写法（如 `4x0603`），未拦截常见的后缀写法（如 `0603x4`、`0402X4`、`RN_0603x4`）。
- **最小复现**（已实测）：`chip_size("0603x4") -> "0603"`、`chip_size("0402X4") -> "0402"`、`chip_size("RN_0603x4") -> "0603"`（期望均返回 `""`）。
- **修复方向**：扩展正则同时匹配 `\d{4}\s*[x×]\s*\d+`（与前置 `\d+\s*[x×]\s*\d{4}` 对称），补充单测。
- **跟踪**：`[ ] CC复现确认` / `[ ] 已修复` / `[ ] 回归测试通过`
