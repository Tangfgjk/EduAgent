"""Bounded exact arithmetic for learner-confirmed artifact constraints, never code execution."""

import ast
from fractions import Fraction
import re


def number(value):
    text = str(value).strip()
    if len(text) > 64 or not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:/[0-9]+)?", text
    ):
        raise ValueError("结构化数值仅支持有限小数或分数")
    try:
        result = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("无效的结构化数值") from exc
    if abs(result) > 10**12 or result.denominator > 10**12:
        raise ValueError("数值超出可验证范围")
    return result


def validate_values(values):
    for key, value in values.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", key):
            raise ValueError("数值字段使用字母开头的英文编号")
        number(value)


def expression(text, values):
    if len(text) > 200:
        raise ValueError("计算表达式过长")
    tree = ast.parse(text, mode="eval")
    allowed = (
        ast.Expression,
        ast.BinOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.UnaryOp,
        ast.UAdd,
        ast.USub,
        ast.Name,
        ast.Load,
        ast.Constant,
    )
    if any(not isinstance(node, allowed) for node in ast.walk(tree)):
        raise ValueError("只允许字段、数字及加减乘除，不执行代码")
    if len(list(ast.walk(tree))) > 60:
        raise ValueError("计算表达式过于复杂")

    def visit(node):
        if isinstance(node, ast.Name):
            if node.id not in values:
                raise ValueError("缺少数值字段：" + node.id)
            return number(values[node.id])
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return number(ast.get_source_segment(text, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            else:
                result = left / right
            if abs(result) > 10**18 or result.denominator > 10**18:
                raise ValueError("计算中间结果超出范围")
            return result
        raise ValueError("只允许字段、数字及加减乘除，不执行代码")

    return visit(tree.body)


def checks(spec, artifact):
    results = []
    for criterion in spec.criteria:
        rule = criterion.rule
        if rule is None:
            continue
        result = {
            "criterion_id": criterion.id,
            "description": criterion.description,
            "method": "deterministic",
            "quote": "",
            "note": "",
        }
        try:
            left, right = (
                expression(rule.left, artifact.values),
                expression(rule.right, artifact.values),
            )
            passed = (
                left == right
                if rule.operator == "eq"
                else left <= right
                if rule.operator == "le"
                else left >= right
            )
            result.update(
                status="met" if passed else "revise",
                note=f"{rule.left} = {left}；{rule.right} = {right}；检查 {rule.operator}。",
                values=dict(artifact.values),
            )
        except (ValueError, SyntaxError, ZeroDivisionError, RecursionError) as exc:
            result.update(status="unknown", note="暂不能验证：" + str(exc))
        results.append(result)
    return results
