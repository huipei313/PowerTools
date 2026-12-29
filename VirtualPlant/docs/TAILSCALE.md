# Tailscale 远程联调

目标：在另一台电脑或手机上访问本机的虚拟靶机，不需要端口映射。

## 安全须知

VirtualPlant 的各协议都**没有密码和加密**，能连上端口的人就能调参。因此：

- 优先监听 Tailscale 地址，而不是 `0.0.0.0`。后者还会对当前局域网开放。
- 不要把这些端口映射到公网，也不要用 Tailscale Funnel 公开。
- 需要限制到具体设备时，在 Tailscale 管理后台配置访问控制。

网页服务会拒绝跨站 WebSocket，并且只接受 IP、单段主机名、`*.local` 和 `*.ts.net`。使用其他域名时，把它加入 `server.yaml` 中 `web` 的 `allowed_hosts`。

## 步骤

1. 两台设备安装 Tailscale 并登录同一网络，在本机确认地址：

```powershell
tailscale ip -4
```

2. 在本目录启动，只监听 Tailscale 地址：

```powershell
uv run virtualplant serve --host (tailscale ip -4)
```

如需同时允许局域网访问，改用 `--host 0.0.0.0`。

监听 Tailscale 地址后，本机浏览器也要使用该地址，`127.0.0.1` 不再可用。

3. 如果远端无法连接，用**管理员** PowerShell 只对 Tailscale 网段放行：

```powershell
New-NetFirewallRule -DisplayName "VirtualPlant TCP (Tailscale)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765,1347,5025 -RemoteAddress 100.64.0.0/10
```

```powershell
New-NetFirewallRule -DisplayName "VirtualPlant UDP (Tailscale)" -Direction Inbound -Action Allow -Protocol UDP -LocalPort 1346 -RemoteAddress 100.64.0.0/10
```

如果首次启动时在系统弹窗中点了“取消”，Windows 会生成一条阻止规则，需要在“高级安全 Windows Defender 防火墙”的入站规则中删除对应的 Python 条目。

4. 在远端测试端口，把地址换成第 1 步的结果：

```powershell
Test-NetConnection 100.x.y.z -Port 8765
```

5. 远端接入：

| 工具 | 设置 |
|---|---|
| 浏览器 | `http://100.x.y.z:8765/` |
| VOFA+ TCP | 协议 JustFloat，接口 TCP 客户端，`100.x.y.z:1347` |
| VOFA+ UDP | 协议 FireWater，接口 UDP，远端 `100.x.y.z:1346`，先发送任意内容 |
| SCPI | 原始 TCP（Raw Socket）`100.x.y.z:5025`，以换行结尾 |

## 常见问题

- **页面返回“Host 不在允许范围内”**：使用了自定义域名，按上文加入 `allowed_hosts`。
- **SCPI 开启输出后自动关断**：心跳超时。开启输出的那个连接需每隔几秒发送任意命令，或用 `SYST:HEAR:TIM 10` 放宽时间。断线重连后需重新执行 `OUTP ON`。
- **波形有缺口**：网络带宽不足时会丢弃旧波形，仿真本身不受影响。可降低时间倍率。
- **不再使用**：管理员 PowerShell 运行下面的命令删除放行规则。

```powershell
Remove-NetFirewallRule -DisplayName "VirtualPlant*"
```
