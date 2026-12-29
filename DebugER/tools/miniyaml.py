"""DebugER 病例使用的严格 YAML 子集解析器（纯标准库）。

与 web/js/yaml.js 行为一致。遇到子集之外或在 YAML 1.1/1.2 间含义不同的写法一律报错，不做猜测。
"""

import json
import re


class YamlError(ValueError):
    def __init__(self, message, line):
        super().__init__(f"第 {line} 行：{message}")
        self.line = line


_INT = re.compile(r"[-+]?(0|[1-9][0-9]*)")
_HEX = re.compile(r"0x[0-9a-fA-F]+")
_FLOAT = re.compile(r"[-+]?([0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)([eE][-+]?[0-9]+)?")
_AMBIGUOUS = re.compile(
    r"(yes|no|on|off)|[-+]?0[0-9]+|[-+]?[0-9][0-9_]*_[0-9_]*|[-+]?[0-9]+(:[0-5]?[0-9])+"
    r"|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}|[-+]?\.(inf|nan)",
    re.IGNORECASE,
)
_BLOCK = re.compile(r"[|>]-?")
_QUOTE_LEAD = " [{,:"
_FLOW_AFTER_COLON = (" ", ",", "]", "}")
_MAX_DEPTH = 50


def _strip_comment(text):
    quote = None
    i = 0
    while i < len(text):
        c = text[i]
        if quote:
            if quote == '"' and c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'" and (i == 0 or text[i - 1] in _QUOTE_LEAD):
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] == " "):
            return text[:i].rstrip()
        i += 1
    return text.rstrip()


def _quoted_end(text, start):
    """返回闭合引号之后的下标；未闭合返回 -1。"""
    quote = text[start]
    i = start + 1
    while i < len(text):
        if quote == '"' and text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            if quote == "'" and text[i + 1 : i + 2] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    return -1


class _Parser:
    def __init__(self, text):
        self.lines = text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
        self.i = 0
        self.depth = 0

    def fail(self, message, line=None):
        raise YamlError(message, (self.i if line is None else line) + 1)

    def peek(self):
        while self.i < len(self.lines):
            raw = self.lines[self.i]
            body = raw.lstrip(" ")
            if body.startswith("\t"):
                self.fail("缩进不能使用 Tab")
            content = _strip_comment(body)
            if content:
                return len(raw) - len(body), content
            self.i += 1
        return None

    def document(self):
        head = self.peek()
        if head == (0, "---"):
            self.i += 1
            head = self.peek()
        if head is None:
            self.fail("文档为空")
        value = self.block(head[0])
        if self.peek() is not None:
            self.fail("存在无法归属的内容（检查缩进，或多文档写法不受支持）")
        return value

    def block(self, indent):
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            self.fail(f"嵌套超过 {_MAX_DEPTH} 层")
        content = self.peek()[1]
        if content == "-" or content.startswith("- "):
            value = self.sequence(indent)
        elif self.split_key(content) is not None:
            value = self.mapping(indent)
        else:
            self.i += 1
            value = self.value(content, indent - 1)
        self.depth -= 1
        return value

    def split_key(self, content):
        if content[0] in "[{":
            return None
        if content[0] in "\"'":
            end = _quoted_end(content, 0)
            if end < 0:
                self.fail("引号未闭合")
            rest = content[end:]
            if rest == ":" or rest.startswith(": "):
                return self.quoted(content[:end]), rest[1:].strip()
            return None
        if content.endswith(":") and ": " not in content:
            return content[:-1].rstrip(), ""
        at = content.find(": ")
        if at < 0:
            return None
        return content[:at].rstrip(), content[at + 2 :].strip()

    def mapping(self, indent):
        out = {}
        while True:
            head = self.peek()
            if head is None or head[0] < indent:
                return out
            if head[0] > indent:
                self.fail("缩进不一致")
            pair = self.split_key(head[1])
            if pair is None or head[1].startswith("- "):
                self.fail("此处应为 `键: 值`")
            key, rest = pair
            if key in out:
                self.fail(f"重复的键 {key}")
            if key == "" or key[0] in "&*!?%@`":
                self.fail(f"不支持的键写法 {key}")
            self.i += 1
            if rest:
                out[key] = self.value(rest, indent)
                continue
            nested = self.peek()
            if nested and nested[0] > indent:
                out[key] = self.block(nested[0])
            elif nested and nested[0] == indent and (nested[1] == "-" or nested[1].startswith("- ")):
                out[key] = self.sequence(indent)
            else:
                out[key] = None

    def sequence(self, indent):
        out = []
        while True:
            head = self.peek()
            if head is None or head[0] < indent:
                return out
            is_item = head[1] == "-" or head[1].startswith("- ")
            if head[0] > indent:
                self.fail("缩进不一致")
            if not is_item:
                return out
            rest = head[1][1:].strip()
            if not rest:
                self.i += 1
                nested = self.peek()
                out.append(self.block(nested[0]) if nested and nested[0] > indent else None)
            elif rest == "-" or rest.startswith("- ") or self.split_key(rest) is not None:
                raw = self.lines[self.i]
                self.lines[self.i] = raw[:indent] + " " + raw[indent + 1 :]
                out.append(self.block(self.peek()[0]))
            else:
                self.i += 1
                out.append(self.value(rest, indent))

    def value(self, text, parent_indent):
        """解析已消费行上的行内值；self.i 指向下一行。"""
        line = self.i - 1
        if text[0] in "|>":
            if not _BLOCK.fullmatch(text):
                self.fail("块标量只支持 | |- > >-", line)
            return self.block_scalar(text, parent_indent)
        if text[0] in "[{":
            return self.flow(text, line)
        if text[0] in "\"'":
            if _quoted_end(text, 0) != len(text):
                self.fail("引号未闭合，或引号后有多余内容", line)
            return self.quoted(text)
        if ": " in text or text.endswith(":"):
            self.fail("普通文本中含 `: `，请加引号", line)
        return self.plain(text, line)

    def block_scalar(self, header, parent_indent):
        body = []
        width = None
        while self.i < len(self.lines):
            raw = self.lines[self.i].rstrip()
            lead = len(raw) - len(raw.lstrip(" "))
            if raw:
                if lead <= parent_indent:
                    break
                if width is None:
                    width = lead
                if lead < width:
                    self.fail("块标量缩进不一致")
                if header[0] == ">" and lead > width:
                    self.fail("折叠块标量中不支持额外缩进")
            body.append(raw[width:] if raw else "")
            self.i += 1
        while body and not body[-1]:
            body.pop()
        if not body:
            return ""
        if header[0] == "|":
            text = "\n".join(body)
        else:
            text = body[0]
            blanks = 0
            for part in body[1:]:
                if not part:
                    blanks += 1
                    continue
                text += "\n" * blanks if blanks else " "
                text += part
                blanks = 0
        return text if header.endswith("-") else text + "\n"

    def quoted(self, text):
        if text[0] == "'":
            return text[1:-1].replace("''", "'")
        try:
            return json.loads(text)
        except ValueError:
            self.fail("双引号字符串含不支持的转义", self.i - 1)

    def plain(self, text, line):
        if text[0] in "&*!%@`":
            self.fail("不支持锚点、别名、标签等高级语法", line)
        if text in ("~", "null", "Null", "NULL"):
            return None
        if text in ("true", "True", "TRUE"):
            return True
        if text in ("false", "False", "FALSE"):
            return False
        if _AMBIGUOUS.fullmatch(text):
            self.fail(f"`{text}` 在不同 YAML 版本中含义不同，请加引号或改写", line)
        if _INT.fullmatch(text):
            return int(text)
        if _HEX.fullmatch(text):
            return int(text, 16)
        if _FLOAT.fullmatch(text):
            return float(text)
        return text

    def flow(self, text, line):
        parts = [text]
        depth = self.flow_depth(text, 0, line)
        while depth > 0:
            if self.i >= len(self.lines):
                self.fail("行内 [] 或 {} 未闭合", line)
            parts.append(_strip_comment(self.lines[self.i].strip()))
            self.i += 1
            depth = self.flow_depth(parts[-1], depth, self.i - 1)
        text = " ".join(parts)
        value, end = self.flow_value(text, 0, line)
        if text[end:].strip():
            self.fail("行内结构之后有多余内容", line)
        return value

    def flow_depth(self, text, depth, line):
        """逐行累计括号深度，返回 0 表示已闭合。"""
        i = 0
        while i < len(text):
            c = text[i]
            if c in "\"'" and (i == 0 or text[i - 1] in _QUOTE_LEAD):
                end = _quoted_end(text, i)
                if end < 0:
                    self.fail("行内结构中的引号未在同一行闭合", line)
                i = end
                continue
            if c in "[{":
                depth += 1
                if depth > _MAX_DEPTH:
                    self.fail(f"嵌套超过 {_MAX_DEPTH} 层", line)
            elif c in "]}":
                depth -= 1
                if depth == 0:
                    return 0
            i += 1
        return depth

    def flow_value(self, text, i, line):
        i = self.skip(text, i, line)
        c = text[i]
        if c == "[":
            out = []
            i = self.skip(text, i + 1, line)
            while text[i] != "]":
                item, i = self.flow_value(text, i, line)
                out.append(item)
                i = self.flow_separator(text, i, "]", line)
            return out, i + 1
        if c == "{":
            out = {}
            i = self.skip(text, i + 1, line)
            while text[i] != "}":
                key, i = self.flow_scalar(text, i, line, True)
                if text[i] != ":":
                    self.fail("行内 {} 中应为 `键: 值`（含逗号的文本请加引号）", line)
                if key in out:
                    self.fail(f"重复的键 {key}", line)
                i = self.skip(text, i + 1, line)
                if text[i] in ",}":
                    out[key] = None
                else:
                    out[key], i = self.flow_value(text, i, line)
                i = self.flow_separator(text, i, "}", line)
            return out, i + 1
        return self.flow_scalar(text, i, line, False)

    def skip(self, text, i, line):
        """只在括号内部调用，后面必然还有字符；走到末尾说明引号或括号配对有误。"""
        while text[i : i + 1] == " ":
            i += 1
        if i >= len(text):
            self.fail("行内 [] 或 {} 未闭合", line)
        return i

    def flow_separator(self, text, i, close, line):
        i = self.skip(text, i, line)
        if text[i] == ",":
            return self.skip(text, i + 1, line)
        if text[i] != close:
            self.fail("行内结构缺少逗号或括号不匹配", line)
        return i

    def flow_scalar(self, text, i, line, is_key):
        if text[i] in "\"'":
            end = _quoted_end(text, i)
            if end < 0:
                self.fail("引号未闭合", line)
            return self.quoted(text[i:end]), self.skip(text, end, line)
        start = i
        while i < len(text) and text[i] not in ",[]{}" and not (text[i] == ":" and text[i + 1 : i + 2] in _FLOW_AFTER_COLON):
            i += 1
        if i >= len(text):
            self.fail("行内 [] 或 {} 未闭合", line)
        token = text[start:i].strip()
        if not token:
            self.fail("行内结构中有空元素", line)
        return (token if is_key else self.plain(token, line)), i


def parse(text):
    return _Parser(text).document()
