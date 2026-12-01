"""Tanooki flight leg pose: FallSlowly with the legs tucked back instead of the flutter kick.

Shared by tools/blender_fallslowly.py (preview .blend) and tools/build_flight_anim.py (game data).
Degrees, in the game's own Euler XYZ bone rotations:
  thigh (Leg1) rz: + swings the leg forward, - back
  knee  (Leg2) rz: - bends the shin back
  foot        rz: 90 is flat, more points the toes
Each value is (mean, sway): sway is a sine over the loop so the legs drift instead of freezing.
"""
import math

LEG_TUCK = {
    'LegL1': {'rx': (-4, 0), 'ry': (10, 1.5), 'rz': (-28, 4)},
    'LegL2': {'rz': (-62, 5)},
    'FootL': {'rx': (2, 0), 'ry': (-4, 0), 'rz': (140, 4)},
    'LegR1': {'rx': (4, 0), 'ry': (-10, 1.5), 'rz': (-22, 4)},
    'LegR2': {'rz': (-70, 5)},
    'FootR': {'rx': (-2, 0), 'ry': (4, 0), 'rz': (140, 4)},
}
PHASE = {'L': 0.0, 'R': math.pi}  # legs sway out of step


def phase(bone):
    return PHASE['L'] if 'L' in bone[-2:] else PHASE['R']


def value(mean, sway, ph, f, frames):
    """Radians at frame f of a loop of `frames` frames."""
    return math.radians(mean + sway * math.sin(2 * math.pi * f / frames + ph))


def slope(mean, sway, ph, f, frames):
    """d value / d frame, radians per frame."""
    w = 2 * math.pi / frames
    return math.radians(sway * w * math.cos(w * f + ph))
