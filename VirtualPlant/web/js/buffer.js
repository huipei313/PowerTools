const HEADER = 28;
const MAGIC = 0x31575056; // "VPW1" 小端

export function decodeWave(data) {
  const view = new DataView(data);
  if (data.byteLength < HEADER || view.getUint32(0, true) !== MAGIC) throw new Error('波形帧格式不符');
  const channels = view.getUint16(4, true);
  const count = view.getUint32(8, true);
  if (data.byteLength !== HEADER + channels * count * 4) throw new Error('波形帧长度不符');
  return {
    channels, epoch: view.getUint16(6, true), count,
    t0: view.getFloat64(12, true), dt: view.getFloat64(20, true),
    values: new Float32Array(data, HEADER, channels * count),
  };
}

/** 环形采样缓存；下标 0 为最旧。通信丢包造成的时间缺口以 NaN 断开。 */
export class WaveBuffer {
  constructor(channels, capacity = 1 << 18) {
    this.capacity = capacity;
    this.time = new Float64Array(capacity);
    this.data = Array.from({ length: channels }, () => new Float32Array(capacity));
    this.head = 0;
    this.length = 0;
    this.dt = 0;
  }

  push(wave) {
    this.dt = wave.dt;
    if (this.length && wave.t0 - this.last > 1.5 * wave.dt) {
      this.#append(this.last + wave.dt, () => NaN);
    }
    for (let k = 0; k < wave.count; k++) {
      const row = k * wave.channels;
      this.#append(wave.t0 + k * wave.dt, (c) => wave.values[row + c]);
    }
  }

  #append(t, value) {
    this.time[this.head] = t;
    for (let c = 0; c < this.data.length; c++) this.data[c][this.head] = value(c);
    this.head = (this.head + 1) % this.capacity;
    if (this.length < this.capacity) this.length++;
  }

  slot(i) { return (this.head - this.length + i + this.capacity) % this.capacity; }
  t(i) { return this.time[this.slot(i)]; }
  value(c, i) { return this.data[c][this.slot(i)]; }
  get first() { return this.t(0); }
  get last() { return this.t(this.length - 1); }

  /** 第一个时间 >= t 的下标。 */
  indexAt(t) {
    let low = 0, high = this.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (this.t(mid) < t) low = mid + 1; else high = mid;
    }
    return low;
  }
}
