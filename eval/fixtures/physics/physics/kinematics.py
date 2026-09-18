from physics.cas import Float, cos, simplify, sin

G = Float(9.81)


def projectile_range(v, theta, g=G):
    """Horizontal range of a projectile launched at speed v and angle theta."""
    expr = v**2 * 2 * sin(theta) * cos(theta) / g
    return simplify(expr)


def max_height(v, theta, g=G):
    expr = (v * sin(theta)) ** 2 / (2 * g)
    return expr
