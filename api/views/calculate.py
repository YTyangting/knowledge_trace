"""Safe arithmetic evaluator used by the answer-checking endpoints."""

import ast
import operator
import re


OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

PERCENT_PATTERN = re.compile(r"(?P<number>(?:\d+(?:\.\d*)?|\.\d+))%")


def _evaluate(node):
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        return OPERATORS[type(node.op)](_evaluate(node.left), _evaluate(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPERATORS:
        return OPERATORS[type(node.op)](_evaluate(node.operand))
    raise ValueError("expression contains unsupported syntax")


def calculator(expression):
    expression = str(expression).strip()
    expression = expression.replace("[", "(").replace("]", ")")
    expression = expression.replace("{", "(").replace("}", ")")
    expression = expression.replace("^", "**")
    expression = PERCENT_PATTERN.sub(r"(\g<number>/100)", expression)
    tree = ast.parse(expression, mode="eval")
    return str(float(_evaluate(tree)))


def accurate(test):
    return calculator(test)
