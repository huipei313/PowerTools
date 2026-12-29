# 协议与插件接口

协议层只通过 `Hub` 访问引擎，引擎不知道有哪些协议。以后接入新的调参协议，按改动大小选一种方式，都不需要修改 `src/`：

| 需求 | 插件口 | 登记位置 |
|---|---|---|
| 沿用 VOFA+ 连接，只换上行调参格式 | `UplinkDecoder` | `vofa` 的 `uplink` 选项 |
| 沿用 VOFA+ 连接，只换下行帧格式 | 编码函数 | `vofa` 的 `frame` 选项 |
| 全新协议或传输方式（串口、MQTT、Modbus 等） | `ProtocolAdapter` | `protocols` 列表的 `type` |
| 增加存档指标（如 IAE、自定义评分） | 指标函数 | `recorder` 的 `metrics` 选项 |
| 给网页或脚本增加方法（如自动整定） | `self.rpc.register` | 在适配器的 `start` 中 |

插件写法统一为 `文件.py:名字`（相对 `server.yaml`）或 `包.模块:名字`。

## 上行解码器

```python
from virtualplant.protocols.uplink import UplinkDecoder

class MyUplink(UplinkDecoder):
    def feed(self, data: bytes) -> list[tuple[str, float]]:
        """data 可能在任意位置被切开，需要自行缓存不完整的帧。"""
        ...
```

每个连接使用独立实例。返回的参数仍会经过名称和范围校验，非法值被拒绝并记入事件。内置 `key_value` 每行解析一条 `参数=数值` 或 `参数:数值`。

## 下行帧

函数签名为 `encode(values: Sequence[float]) -> bytes`。

## 存档指标

```python
def iae(t, v, t0):
    """t：时间列表（秒）；v：该通道数值；t0：触发时刻。返回的指标会出现在对比表中。"""
    dt = t[1] - t[0]
    end = sum(v[-len(v) // 10:]) / len(v[-len(v) // 10:])
    return {"iae": sum(abs(x - end) for ti, x in zip(t, v) if ti >= t0) * dt}
```

登记为 `metrics: [basic, iae.py:iae]`。无法计算时返回 `None`。指标抛出异常只会丢弃该次存档，并在事件中提示。

## 完整协议

可运行示例见 [examples/protocol_plugin/line_tuner.py](../examples/protocol_plugin/line_tuner.py)。

```python
from virtualplant.protocols.base import ProtocolAdapter

class MyProtocol(ProtocolAdapter):
    OPTIONS = {"host": None, "port": 9000}   # 允许的选项及默认值

    async def start(self): ...
    async def stop(self): ...
```

`self.hub` 常用接口：

| 接口 | 作用 |
|---|---|
| `set_params({名: 值}, 来源)` | 原子调参，越界抛出 `VirtualPlantError` 子类 |
| `set_output(开关, 来源)`、`clear_trip()` | 输出与保护 |
| `inject_fault(id)`、`clear_fault(id)` | 故障 |
| `load_preset(名)`、`reset()`、`set_paused()`、`set_time_scale()` | 仿真控制 |
| `describe()`、`state()` | 预设描述与当前状态 |
| `subscribe(fn)` | 订阅 `SampleBlock(epoch, t0, dt, rows)`，返回取消函数 |
| `on_event(fn)` | 订阅事件，返回取消函数 |
| `watch_average(名, 真实秒)`、`average(名)` | 登记并读取滑动平均，切换预设或倍率后自动重算窗口 |
| `link_ok(self.name)` | 发送或处理前调用；返回假时丢弃，以支持丢包故障 |

回调在仿真循环内同步执行，不要阻塞。

## JSON-RPC 2.0

地址 `ws://主机:8765/ws`，支持批处理和通知。

| 方法 | 参数 |
|---|---|
| `system.info`、`system.describe`、`state.get`、`event.history`、`rpc.methods` | 无 |
| `preset.list` / `preset.load` | 无 / `name` |
| `param.get` | `name`，省略则返回全部 |
| `param.set` | `name` + `value`，或 `values` 对象（全部合法才生效） |
| `param.reset` | 无 |
| `param.export` | 无，返回 `name`、`text`：参数、控制周期、`ki*Ts` 换算与移植提醒 |
| `output.set` | `on` |
| `protection.clear` | 无 |
| `fault.list` / `fault.inject` / `fault.clear` | 无 / `id` / `id`，省略则全部清除 |
| `sim.pause` / `sim.reset` / `sim.speed` | `paused` / 无 / `time_scale` |
| `wave.subscribe` / `wave.unsubscribe` | `format`（`json` / `binary`）、`channels` / 无 |
| `scpi.execute` / `scpi.commands` | `line`，返回 `reply`、`error`、`controls`（本连接是否为输出主控） / 无 |
| `record.status` / `record.auto` | 无 / `enabled` |
| `record.save` / `record.list` | `label`（可省略） / 无 |
| `record.get` / `record.wave` | `id` / `id` + `signal`（保留尖峰的缩略波形） |
| `record.compare` | `a`、`b`；返回 `warnings`、不同的 `params` 和各通道 `metrics` |
| `record.apply` / `record.keep` / `record.delete` | `id` / `id` + `label` / `id` |

服务端推送 `wave`（波形）、`event`（事件）和 `state`（每秒 10 次）通知。

错误码：标准 JSON-RPC 错误码，另有 `-32001` 表示保护锁存中拒绝开启输出。

二进制波形帧为小端，28 字节头加数据：

| 偏移 | 类型 | 内容 |
|---|---|---|
| 0 | 4 字节 | `VPW1` |
| 4 | uint16 | 通道数 |
| 6 | uint16 | epoch 低 16 位，切换预设或复位后变化 |
| 8 | uint32 | 采样数 |
| 12 | float64 | 首个采样的仿真时间（秒） |
| 20 | float64 | 采样间隔（秒） |
| 28 | float32[] | 按采样交织的各通道数据 |

## VOFA+

- **JustFloat**：每帧为各通道 float32 小端，后接 `00 00 80 7F`。该帧尾与正无穷同码，因此非有限值会先替换为有限值。
- **FireWater**：`vp:值1,值2,...\n`。
- 通道顺序与预设 `channels` 一致。超过 `max_rate_hz` 时等间隔抽取。
- UDP 对端 10 分钟没有发来数据就停止推流；最多同时 8 个，满员时新对端替换最久未发数据的一个。`targets` 中的固定目标不受此限制。
