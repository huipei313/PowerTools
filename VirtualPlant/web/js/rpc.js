import { decodeWave } from './buffer.js';

/** JSON-RPC 2.0 over WebSocket，断线自动重连。 */
export class RpcClient {
  constructor(url, { onNotify, onWave, onStatus }) {
    Object.assign(this, { url, onNotify, onWave, onStatus });
    this.pending = new Map();
    this.nextId = 1;
    this.connect();
  }

  connect() {
    const ws = this.ws = new WebSocket(this.url);
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => this.onStatus(true);
    ws.onclose = () => {
      for (const { reject } of this.pending.values()) reject(new Error('连接已断开'));
      this.pending.clear();
      this.onStatus(false);
      setTimeout(() => this.connect(), 1000);
    };
    ws.onmessage = ({ data }) => {
      if (typeof data !== 'string') return this.onWave(decodeWave(data));
      const message = JSON.parse(data);
      if (message.method) return this.onNotify(message.method, message.params);
      const waiter = this.pending.get(message.id);
      if (!waiter) return;
      this.pending.delete(message.id);
      if (message.error) waiter.reject(Object.assign(new Error(message.error.message), { code: message.error.code }));
      else waiter.resolve(message.result);
    };
  }

  call(method, params = {}) {
    if (this.ws.readyState !== WebSocket.OPEN) return Promise.reject(new Error('未连接到仿真服务'));
    const id = this.nextId++;
    this.ws.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
}
