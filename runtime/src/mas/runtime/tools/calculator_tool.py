"""Calculator tool for arithmetic operations.

Simple calculator demonstrating tool-based design pattern orchestration.
"""

import ast
import logging
import math
import operator
import re
from typing import Any, Dict

from ..contracts import ToolContract

logger = logging.getLogger(__name__)

# Operators allowed in safe expression evaluation
_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
    ast.Mod: operator.mod,
}


def _safe_eval_expr(node: ast.AST) -> float:
    """Recursively evaluate an AST node using only whitelisted operators."""
    if isinstance(node, ast.Expression):
        return _safe_eval_expr(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _safe_eval_expr(node.left)
        right = _safe_eval_expr(node.right)
        return _SAFE_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_safe_eval_expr(node.operand))
    if isinstance(node, ast.Call):
        # Allow only sqrt
        if isinstance(node.func, ast.Name) and node.func.id == "sqrt" and len(node.args) == 1:
            return math.sqrt(_safe_eval_expr(node.args[0]))
    raise ValueError(f"Unsupported expression node: {ast.dump(node)}")


def safe_eval_math(expr: str) -> float:
    """Safely evaluate a mathematical expression via AST whitelisting."""
    tree = ast.parse(expr.strip(), mode="eval")
    return float(_safe_eval_expr(tree))


class CalculatorTool(ToolContract):
    """Simple calculator for arithmetic operations."""
    
    def get_name(self) -> str:
        return "calculator"
    
    def get_description(self) -> str:
        return "Performs arithmetic calculations. Provide either an expression string (e.g., '2+2', '15.7*23.4') or structured operation with operands."
    
    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "Mathematical expression to evaluate (e.g., '2+2', '15.7 * 23.4', '100 / 4')"
                },
                "operation": {
                    "type": "string",
                    "enum": ["add", "subtract", "multiply", "divide", "power", "sqrt"],
                    "description": "The arithmetic operation to perform (alternative to expression)"
                },
                "a": {
                    "type": "number",
                    "description": "First operand (when using operation)"
                },
                "b": {
                    "type": "number",
                    "description": "Second operand (when using operation, not used for sqrt)"
                }
            },
            "required": []
        }
    
    def _parse_expression(self, expr: str) -> Dict[str, Any]:
        """Parse a simple mathematical expression."""
        expr = expr.strip()
        
        # Try to match: number operator number
        patterns = [
            (r'([\d.]+)\s*\+\s*([\d.]+)', 'add'),
            (r'([\d.]+)\s*-\s*([\d.]+)', 'subtract'),
            (r'([\d.]+)\s*\*\s*([\d.]+)', 'multiply'),
            (r'([\d.]+)\s*×\s*([\d.]+)', 'multiply'),
            (r'([\d.]+)\s*/\s*([\d.]+)', 'divide'),
            (r'([\d.]+)\s*÷\s*([\d.]+)', 'divide'),
            (r'([\d.]+)\s*\*\*\s*([\d.]+)', 'power'),
            (r'([\d.]+)\s*\^\s*([\d.]+)', 'power'),
        ]
        
        for pattern, operation in patterns:
            match = re.match(pattern, expr)
            if match:
                return {
                    'operation': operation,
                    'a': float(match.group(1)),
                    'b': float(match.group(2))
                }
        
        # Check for sqrt
        sqrt_match = re.match(r'sqrt\s*\(\s*([\d.]+)\s*\)', expr)
        if sqrt_match:
            return {
                'operation': 'sqrt',
                'a': float(sqrt_match.group(1)),
                'b': 0
            }
        
        # If no pattern matches, try to evaluate as a safe expression
        try:
            result = safe_eval_math(expr)
            return {'direct_result': result}
        except Exception:
            return {'error': f"Cannot parse expression: {expr}"}
    
    def execute(self, **kwargs) -> Dict[str, Any]:
        """Execute the calculation."""
        # Handle expression parameter
        if 'expression' in kwargs and kwargs['expression']:
            parsed = self._parse_expression(str(kwargs['expression']))
            if 'error' in parsed:
                return parsed
            if 'direct_result' in parsed:
                return {'result': parsed['direct_result']}
            # Use parsed operation
            operation = parsed['operation']
            a = parsed['a']
            b = parsed.get('b', 0)
        else:
            # Use structured parameters
            operation = kwargs.get("operation")
            a = float(kwargs.get("a", 0))
            b = float(kwargs.get("b", 0))
        
        try:
            if operation == "add":
                result = a + b
            elif operation == "subtract":
                result = a - b
            elif operation == "multiply":
                result = a * b
            elif operation == "divide":
                if b == 0:
                    return {"error": "Division by zero"}
                result = a / b
            elif operation == "power":
                result = a ** b
            elif operation == "sqrt":
                if a < 0:
                    return {"error": "Cannot compute square root of negative number"}
                result = a ** 0.5
            else:
                return {"error": f"Unknown operation: {operation}"}
            
            return {
                "result": result,
                "operation": operation,
                "operands": {"a": a, "b": b} if operation != "sqrt" else {"a": a}
            }
        except Exception as e:
            logger.debug("Calculator operation failed", exc_info=True)
            return {"error": str(e)}
