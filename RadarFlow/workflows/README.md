# 多 Agent 编排与调度

| 文件 | 用途 |
|---|---|
| `entity_audit.workflow.js` | 模式 A：每批实体两路独立采集 → 一路交叉审核 → `radarflow render` |
| `daily_radar.workflow.js` | 模式 B：每个关注源一路采集 → 一路审核 → `radarflow render` |
| `prompts/*.txt` | 可直接粘贴或用于定时任务的提示词 |
| `run_scheduled.ps1` | 供 Windows 任务计划调用 Claude Code CLI，默认只预览 |

## 手动运行

1. 复制 `topics/template_*.yaml` 为自己的主题（提示词默认使用 `topics/my_radar.yaml`、`topics/my_audit.yaml`）并修改内容。
2. 在 `RadarFlow` 目录打开 Claude Code，粘贴 `prompts/` 中对应的提示词。

Workflow 脚本不能读写文件，因此主题先由 `radarflow plan` 转成 `args`；各子 Agent 把 JSON 写入 `args.run_dir`，最后由 CLI 统一校验与合并。每次 `plan` 都会给出新的 `run_dir`，不会混入上一次的结果。

> 提醒：`plan` 的输出含本机绝对路径（子 Agent 写文件时需要），只供本机使用，请勿外发或提交。

可在 `args` 中追加的参数：

| 参数 | 适用 | 含义 |
|---|---|---|
| `batch_size` | 模式 A | 每批实体数，正整数，默认 5。Agent 总数为 `批数 × 3 + 1` |
| `commit_history` | 模式 B | 为 `true` 时把入选条目写入 `state/<主题 id>.history.json`；默认不写，可反复预览 |

## 定时运行

### 方式一：Claude 桌面应用的定时任务

新建定时任务，工作目录选 `RadarFlow`，提示词粘贴 `prompts/daily_radar.txt`。

### 方式二：Windows 任务计划 + Claude Code CLI

需要 `claude` 命令在 PATH 中并已登录；也可用 `-ClaudePath` 指定完整路径。

先预览，不会启动 Claude：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\workflows\run_scheduled.ps1 -PromptFile .\workflows\prompts\daily_radar.txt
```

加 `-Execute` 手动跑通一次后，再注册每天 08:00 的任务（在 `RadarFlow` 目录执行）：

```powershell
$dir = (Get-Location).Path
$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$dir\workflows\run_scheduled.ps1`" -PromptFile `"$dir\workflows\prompts\daily_radar.txt`" -Execute"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Daily -At '08:00'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName 'RadarFlow Daily' -Action $action -Trigger $trigger -Settings $settings
```

删除任务：

```powershell
Unregister-ScheduledTask -TaskName 'RadarFlow Daily'
```

## 安全提示

- 采集 Agent 会读取不受信任的网页。`run_scheduled.ps1` 只预先放行 `radarflow` 命令，不要改成放行任意 Shell。其中的 `Write` 没有限制目录，首次运行后请用 `git status` 检查有没有意外改动。
- 不要把 Webhook、Token 写进主题、提示词或任务计划参数。RadarFlow 不含发送功能；如需推送，请自行检查 dry-run 文件后另行发送。
