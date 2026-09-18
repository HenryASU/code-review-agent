"""Tiny stand-in for a computer-algebra system (sympy-like API surface)."""


class Expr:
    pass


class Float(Expr):
    def __init__(self, value: float):
        self.value = value


class Rational(Expr):
    def __init__(self, p: int, q: int):
        self.p, self.q = p, q


def sin(x) -> Expr: ...
def cos(x) -> Expr: ...


def simplify(expr: Expr) -> Expr:
    """General-purpose simplification. Tries many strategies; slow, and may rewrite trig into exp/other forms."""
    return expr


def trigsimp(expr: Expr) -> Expr:
    """Simplify using trigonometric identities only; keeps the result in trig form."""
    return expr


def nsimplify(expr: Expr) -> Expr:
    """Replace floats with nearby rationals."""
    return expr
