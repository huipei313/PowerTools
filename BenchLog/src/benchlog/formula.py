"""Arithmetic formulas evaluated through an AST whitelist (never eval/exec)."""

from __future__ import annotations

import ast
import math
import operator
from collections.abc import Mapping

from . import BenchLogError

MAX_LENGTH = 500
MAX_DEPTH = 40

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS = {
    "abs": (abs, 1, 1),
    "sqrt": (math.sqrt, 1, 1),
    "exp": (math.exp, 1, 1),
    "ln": (math.log, 1, 1),
    "log10": (math.log10, 1, 1),
    "min": (min, 2, 16),
    "max": (max, 2, 16),
}
_CONSTANTS = {"pi": math.pi}

RESERVED_NAMES = frozenset(_FUNCTIONS) | frozenset(_CONSTANTS)


class FormulaError(BenchLogError):
    pass


class Formula:
    def __init__(self, text: str):
        if not isinstance(text, str) or not text.strip():
            raise FormulaError("公式不能为空")
        if len(text) > MAX_LENGTH:
            raise FormulaError(f"公式过长（上限 {MAX_LENGTH} 字符）")
        self.text = text.strip()
        try:
            self._root = ast.parse(self.text, mode="eval").body
        except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
            raise FormulaError(f"公式语法错误：{self.text}") from exc
        self.names = self._validate()

    def _validate(self) -> frozenset[str]:
        names: set[str] = set()
        stack: list[tuple[ast.AST, int]] = [(self._root, 1)]
        while stack:
            node, depth = stack.pop()
            if depth > MAX_DEPTH:
                raise FormulaError(f"公式嵌套过深（上限 {MAX_DEPTH} 层）")
            if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
                children = [node.left, node.right]
            elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
                children = [node.operand]
            elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
                try:
                    finite = math.isfinite(float(node.value))
                except OverflowError:
                    finite = False
                if not finite:
                    raise FormulaError("公式中的常数超出范围")
                children = []
            elif isinstance(node, ast.Name):
                if node.id in _FUNCTIONS:
                    raise FormulaError(f"函数 {node.id} 必须带参数调用")
                if node.id not in _CONSTANTS:
                    names.add(node.id)
                children = []
            elif isinstance(node, ast.Call):
                children = self._validate_call(node)
            else:
                raise FormulaError(f"公式包含不允许的语法：{type(node).__name__}")
            stack.extend((child, depth + 1) for child in children)
        return frozenset(names)

    @staticmethod
    def _validate_call(node: ast.Call) -> list[ast.expr]:
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise FormulaError("公式只允许调用：" + ", ".join(sorted(_FUNCTIONS)))
        _, low, high = _FUNCTIONS[node.func.id]
        if node.keywords or not low <= len(node.args) <= high:
            raise FormulaError(f"函数 {node.func.id} 的参数个数不正确")
        return node.args

    def evaluate(self, values: Mapping[str, float]) -> float:
        missing = sorted(self.names - values.keys())
        if missing:
            raise FormulaError("缺少输入：" + ", ".join(missing))
        try:
            result = self._eval(self._root, values)
        except ZeroDivisionError as exc:
            raise FormulaError("除数为 0") from exc
        except OverflowError as exc:
            raise FormulaError("数值溢出") from exc
        except (ValueError, TypeError) as exc:
            raise FormulaError("超出函数定义域") from exc
        return result

    def _eval(self, node: ast.AST, values: Mapping[str, float]) -> float:
        # Checked at every step: 1/inf or abs(complex) would otherwise turn into a plausible number.
        result = self._compute(node, values)
        if isinstance(result, complex) or not math.isfinite(result):
            raise FormulaError("计算过程出现非有限实数")
        return result

    def _compute(self, node: ast.AST, values: Mapping[str, float]) -> float:
        # Everything is a float, so ** overflows quickly instead of building huge integers.
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return _CONSTANTS[node.id] if node.id in _CONSTANTS else float(values[node.id])
        if isinstance(node, ast.BinOp):
            return _BINARY[type(node.op)](self._eval(node.left, values), self._eval(node.right, values))
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](self._eval(node.operand, values))
        return _FUNCTIONS[node.func.id][0](*(self._eval(arg, values) for arg in node.args))
