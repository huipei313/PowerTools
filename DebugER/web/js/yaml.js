// 严格 YAML 子集解析器，与 tools/miniyaml.py 行为一致（tests/ 会逐个病例比对结果）。
window.DebugER = window.DebugER || {};

DebugER.Yaml = (function () {
  "use strict";

  const INT = /^[-+]?(0|[1-9][0-9]*)$/;
  const HEX = /^0x[0-9a-fA-F]+$/;
  const FLOAT = /^[-+]?([0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)([eE][-+]?[0-9]+)?$/;
  const AMBIGUOUS = new RegExp(
    "^((yes|no|on|off)|[-+]?0[0-9]+|[-+]?[0-9][0-9_]*_[0-9_]*|[-+]?[0-9]+(:[0-5]?[0-9])+" +
      "|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}|[-+]?\\.(inf|nan))$",
    "i"
  );
  const QUOTE_LEAD = " [{,:";
  const MAX_DEPTH = 50;

  const isQuote = (c) => c === '"' || c === "'";
  const isItem = (text) => text === "-" || text.startsWith("- ");
  const setKey = (map, key, value) =>
    Object.defineProperty(map, key, { value, enumerable: true, configurable: true, writable: true });

  function stripComment(text) {
    let quote = null;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quote) {
        if (quote === '"' && c === "\\") i++;
        else if (c === quote) quote = null;
      } else if (isQuote(c) && (i === 0 || QUOTE_LEAD.includes(text[i - 1]))) {
        quote = c;
      } else if (c === "#" && (i === 0 || text[i - 1] === " ")) {
        return text.slice(0, i).trimEnd();
      }
    }
    return text.trimEnd();
  }

  function quotedEnd(text, start) {
    const quote = text[start];
    let i = start + 1;
    while (i < text.length) {
      if (quote === '"' && text[i] === "\\") {
        i += 2;
        continue;
      }
      if (text[i] === quote) {
        if (quote === "'" && text[i + 1] === "'") {
          i += 2;
          continue;
        }
        return i + 1;
      }
      i++;
    }
    return -1;
  }

  class Parser {
    constructor(text) {
      this.lines = text.replace(/^\ufeff/, "").replace(/\r\n/g, "\n").split("\n");
      this.i = 0;
      this.depth = 0;
    }

    fail(message, line = this.i) {
      throw new Error(`第 ${line + 1} 行：${message}`);
    }

    peek() {
      while (this.i < this.lines.length) {
        const raw = this.lines[this.i];
        const body = raw.replace(/^ +/, "");
        if (body.startsWith("\t")) this.fail("缩进不能使用 Tab");
        const content = stripComment(body);
        if (content) return { indent: raw.length - body.length, content };
        this.i++;
      }
      return null;
    }

    document() {
      let head = this.peek();
      if (head && head.indent === 0 && head.content === "---") {
        this.i++;
        head = this.peek();
      }
      if (!head) this.fail("文档为空");
      const value = this.block(head.indent);
      if (this.peek()) this.fail("存在无法归属的内容（检查缩进，或多文档写法不受支持）");
      return value;
    }

    block(indent) {
      if (++this.depth > MAX_DEPTH) this.fail(`嵌套超过 ${MAX_DEPTH} 层`);
      const { content } = this.peek();
      let value;
      if (isItem(content)) value = this.sequence(indent);
      else if (this.splitKey(content)) value = this.mapping(indent);
      else {
        this.i++;
        value = this.value(content, indent - 1);
      }
      this.depth--;
      return value;
    }

    splitKey(content) {
      if ("[{".includes(content[0])) return null;
      if (isQuote(content[0])) {
        const end = quotedEnd(content, 0);
        if (end < 0) this.fail("引号未闭合");
        const rest = content.slice(end);
        if (rest === ":" || rest.startsWith(": ")) return [this.quoted(content.slice(0, end)), rest.slice(1).trim()];
        return null;
      }
      const at = content.indexOf(": ");
      if (at < 0) return content.endsWith(":") ? [content.slice(0, -1).trimEnd(), ""] : null;
      return [content.slice(0, at).trimEnd(), content.slice(at + 2).trim()];
    }

    mapping(indent) {
      const out = {};
      for (;;) {
        const head = this.peek();
        if (!head || head.indent < indent) return out;
        if (head.indent > indent) this.fail("缩进不一致");
        const pair = isItem(head.content) ? null : this.splitKey(head.content);
        if (!pair) this.fail("此处应为 `键: 值`");
        const [key, rest] = pair;
        if (Object.hasOwn(out, key)) this.fail(`重复的键 ${key}`);
        if (key === "" || "&*!?%@`".includes(key[0])) this.fail(`不支持的键写法 ${key}`);
        this.i++;
        if (rest) {
          setKey(out, key, this.value(rest, indent));
          continue;
        }
        const nested = this.peek();
        if (nested && nested.indent > indent) setKey(out, key, this.block(nested.indent));
        else if (nested && nested.indent === indent && isItem(nested.content)) setKey(out, key, this.sequence(indent));
        else setKey(out, key, null);
      }
    }

    sequence(indent) {
      const out = [];
      for (;;) {
        const head = this.peek();
        if (!head || head.indent < indent) return out;
        if (head.indent > indent) this.fail("缩进不一致");
        if (!isItem(head.content)) return out;
        const rest = head.content.slice(1).trim();
        if (!rest) {
          this.i++;
          const nested = this.peek();
          out.push(nested && nested.indent > indent ? this.block(nested.indent) : null);
        } else if (isItem(rest) || this.splitKey(rest)) {
          const raw = this.lines[this.i];
          this.lines[this.i] = raw.slice(0, indent) + " " + raw.slice(indent + 1);
          out.push(this.block(this.peek().indent));
        } else {
          this.i++;
          out.push(this.value(rest, indent));
        }
      }
    }

    value(text, parentIndent) {
      const line = this.i - 1;
      if ("|>".includes(text[0])) {
        if (!/^[|>]-?$/.test(text)) this.fail("块标量只支持 | |- > >-", line);
        return this.blockScalar(text, parentIndent);
      }
      if ("[{".includes(text[0])) return this.flow(text, line);
      if (isQuote(text[0])) {
        if (quotedEnd(text, 0) !== text.length) this.fail("引号未闭合，或引号后有多余内容", line);
        return this.quoted(text);
      }
      if (text.includes(": ") || text.endsWith(":")) this.fail("普通文本中含 `: `，请加引号", line);
      return this.plain(text, line);
    }

    blockScalar(header, parentIndent) {
      const body = [];
      let width = null;
      while (this.i < this.lines.length) {
        const raw = this.lines[this.i].trimEnd();
        const lead = raw.length - raw.replace(/^ +/, "").length;
        if (raw) {
          if (lead <= parentIndent) break;
          if (width === null) width = lead;
          if (lead < width) this.fail("块标量缩进不一致");
          if (header[0] === ">" && lead > width) this.fail("折叠块标量中不支持额外缩进");
        }
        body.push(raw ? raw.slice(width) : "");
        this.i++;
      }
      while (body.length && !body[body.length - 1]) body.pop();
      if (!body.length) return "";
      let text = body[0];
      if (header[0] === "|") {
        text = body.join("\n");
      } else {
        let blanks = 0;
        for (const part of body.slice(1)) {
          if (!part) {
            blanks++;
            continue;
          }
          text += (blanks ? "\n".repeat(blanks) : " ") + part;
          blanks = 0;
        }
      }
      return header.endsWith("-") ? text : text + "\n";
    }

    quoted(text) {
      if (text[0] === "'") return text.slice(1, -1).replace(/''/g, "'");
      try {
        return JSON.parse(text);
      } catch {
        return this.fail("双引号字符串含不支持的转义", this.i - 1);
      }
    }

    plain(text, line) {
      if ("&*!%@`".includes(text[0])) this.fail("不支持锚点、别名、标签等高级语法", line);
      if (["~", "null", "Null", "NULL"].includes(text)) return null;
      if (["true", "True", "TRUE"].includes(text)) return true;
      if (["false", "False", "FALSE"].includes(text)) return false;
      if (AMBIGUOUS.test(text)) this.fail(`\`${text}\` 在不同 YAML 版本中含义不同，请加引号或改写`, line);
      if (INT.test(text) || HEX.test(text) || FLOAT.test(text)) return Number(text);
      return text;
    }

    flow(text, line) {
      const parts = [text];
      let depth = this.flowDepth(text, 0, line);
      while (depth > 0) {
        if (this.i >= this.lines.length) this.fail("行内 [] 或 {} 未闭合", line);
        const next = stripComment(this.lines[this.i].trim());
        this.i++;
        parts.push(next);
        depth = this.flowDepth(next, depth, this.i - 1);
      }
      text = parts.join(" ");
      const [value, end] = this.flowValue(text, 0, line);
      if (text.slice(end).trim()) this.fail("行内结构之后有多余内容", line);
      return value;
    }

    // 逐行累计括号深度，返回 0 表示已闭合；每行只扫描一次，未闭合的大文件不会拖垮页面
    flowDepth(text, depth, line) {
      for (let i = 0; i < text.length; i++) {
        const c = text[i];
        if (isQuote(c) && (i === 0 || QUOTE_LEAD.includes(text[i - 1]))) {
          const end = quotedEnd(text, i);
          if (end < 0) this.fail("行内结构中的引号未在同一行闭合", line);
          i = end - 1;
        } else if ("[{".includes(c)) {
          if (++depth > MAX_DEPTH) this.fail(`嵌套超过 ${MAX_DEPTH} 层`, line);
        } else if ("]}".includes(c) && --depth === 0) {
          return 0;
        }
      }
      return depth;
    }

    flowValue(text, i, line) {
      i = this.skip(text, i, line);
      if (text[i] === "[") {
        const out = [];
        i = this.skip(text, i + 1, line);
        while (text[i] !== "]") {
          let item;
          [item, i] = this.flowValue(text, i, line);
          out.push(item);
          i = this.flowSeparator(text, i, "]", line);
        }
        return [out, i + 1];
      }
      if (text[i] === "{") {
        const out = {};
        i = this.skip(text, i + 1, line);
        while (text[i] !== "}") {
          let key;
          let item = null;
          [key, i] = this.flowScalar(text, i, line, true);
          if (text[i] !== ":") this.fail("行内 {} 中应为 `键: 值`（含逗号的文本请加引号）", line);
          if (Object.hasOwn(out, key)) this.fail(`重复的键 ${key}`, line);
          i = this.skip(text, i + 1, line);
          if (!",}".includes(text[i])) [item, i] = this.flowValue(text, i, line);
          setKey(out, key, item);
          i = this.flowSeparator(text, i, "}", line);
        }
        return [out, i + 1];
      }
      return this.flowScalar(text, i, line, false);
    }

    // 只在括号内部调用，后面必然还有字符；走到末尾说明引号或括号配对有误
    skip(text, i, line) {
      while (text[i] === " ") i++;
      if (i >= text.length) this.fail("行内 [] 或 {} 未闭合", line);
      return i;
    }

    flowSeparator(text, i, close, line) {
      i = this.skip(text, i, line);
      if (text[i] === ",") return this.skip(text, i + 1, line);
      if (text[i] !== close) this.fail("行内结构缺少逗号或括号不匹配", line);
      return i;
    }

    flowScalar(text, i, line, isKey) {
      if (isQuote(text[i])) {
        const end = quotedEnd(text, i);
        if (end < 0) this.fail("引号未闭合", line);
        return [this.quoted(text.slice(i, end)), this.skip(text, end, line)];
      }
      const start = i;
      while (i < text.length && !",[]{}".includes(text[i]) && !(text[i] === ":" && " ,]}".includes(text[i + 1]))) i++;
      if (i >= text.length) this.fail("行内 [] 或 {} 未闭合", line);
      const token = text.slice(start, i).trim();
      if (!token) this.fail("行内结构中有空元素", line);
      return [isKey ? token : this.plain(token, line), i];
    }
  }

  return { parse: (text) => new Parser(text).document() };
})();
