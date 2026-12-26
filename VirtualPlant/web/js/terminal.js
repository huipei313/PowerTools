import { element } from './controls.js';

export function appendLine(log, text, className = '') {
  const pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
  log.append(element('div', { textContent: text, className }));
  while (log.childElementCount > 300) log.firstElementChild.remove();
  if (pinned) log.scrollTop = log.scrollHeight;
}

/** 通过 JSON-RPC 的 scpi.execute 复用服务端同一个 SCPI 解释器。 */
export class ScpiTerminal {
  constructor(rpc, $) {
    this.rpc = rpc;
    this.log = $('scpi-log');
    this.section = $('scpi');
    this.commands = $('scpi-commands');
    const input = $('scpi-input'), beat = $('beat');
    const history = [];
    let cursor = 0, used = false;
    $('scpi-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const line = input.value.trim();
      if (!line) return;
      history.push(line);
      cursor = history.length;
      input.value = '';
      used = true;
      this.execute(line);
    });
    input.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
      e.preventDefault();
      cursor = Math.max(0, Math.min(history.length, cursor + (e.key === 'ArrowUp' ? -1 : 1)));
      input.value = history[cursor] ?? '';
    });
    // 只有在本终端发过命令后才发心跳，不替其他 SCPI 客户端续命。
    setInterval(() => {
      if (beat.checked && used && !this.section.hidden) rpc.call('scpi.execute', { line: 'SYST:HEAR' }).catch(() => {});
    }, 1000);
    this.input = input;
  }

  async refresh() {
    const headers = await this.rpc.call('scpi.commands').catch(() => null);
    this.section.hidden = !headers;
    this.commands.replaceChildren(...(headers ?? []).map((h) => {
      const button = element('button', { type: 'button', textContent: h });
      button.addEventListener('click', () => {
        this.input.value = h.replace(/\[[^\]]*\]/g, '').replace(/^:/, '').replace(/[a-z]+/g, '');
        this.input.focus();
      });
      return button;
    }));
  }

  async execute(line) {
    appendLine(this.log, '> ' + line, 'sent');
    try {
      const { reply, error } = await this.rpc.call('scpi.execute', { line });
      if (reply !== null) appendLine(this.log, reply);
      if (error) appendLine(this.log, error, 'error');
    } catch (e) {
      appendLine(this.log, e.message, 'error');
    }
  }
}
