# BOMGuard

通用硬件 BOM 与工程静态检查工具（类似硬件界的 ESLint）：支持立创 EDA Pro `.epro2` 与通用 CSV / Excel BOM（Altium Designer / KiCad / 立创导出），通过声明式 `rules.yaml` 检查阻容值-料号冲突、缺失采购信息、降额风险与两版工程 Diff。

- **当前状态**：待 Claude 构建
- **任务说明**：[PROMPT.md](PROMPT.md)
- **全局规范**：[../CLAUDE.md](../CLAUDE.md)

## 规划目录结构

```text
BOMGuard/
├── pyproject.toml
├── README.md
├── PROMPT.md
├── src/bomguard/   # 格式适配器、料号解析器、声明式规则引擎、CLI 与 HTML 报告
├── rules/          # 通用默认规则（rules.yaml）与可选电源轨降额示例（rails.example.yaml）
└── tests/          # 含正常 BOM、错料 BOM、封装误改 V2 BOM 的合成用例与 pytest
```

## 快速启动

待 Claude 完成实现后在此补充 CLI 用法（`bomguard check` / `bomguard diff`）与示例命令。
