"""Bake bones posed in Blender into game-space per-frame values for tools/build_flight_anim.py.

Run:  blender -b re/anim/TanookiMario_Flightedit.blend --python tools/bake_blend_pose.py -- [bone ...]
Default bones: FootL FootR Spine. Add --tail to also bake the tail (JointRoot Tail1 Tail2) into 'tail'. Writes re/anim/flight_pose_edit.json:
  {bone: {'rx': [radians at game frame 0..N], 'ry': [...], 'rz': [...]}}
Game frame f is Blender frame f + 1 (see tools/blender_fallslowly.py). Also checks the conversion
against the game's own FallSlowly data on bones that were not posed.

Whole-anim mode (a new anim with its own length, e.g. Flutter):
  blender -b re/anim/TanookiMario_Flutter.blend --python tools/bake_blend_pose.py -- --full --frames=48 --out=re/anim/flutter/flutter_pose.json
bakes every bone FallSlowly animates (body and tail), all slots (rotation, translation, scale),
over game frames 0..48, and checks the bones it leaves out are at their bind pose.
"""
import json
import math
import os
import sys

import bpy
from mathutils import Euler, Matrix

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cgfx import CGFX  # noqa: E402
from flight_pose import LEG_TUCK  # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, '..', 're', 'anim'))
argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OPTS = {a.split('=')[0]: (a.split('=', 1) + [''])[1] for a in argv if a.startswith('--') and a != '--tail'}
argv = [a for a in argv if not a.startswith('--') or a == '--tail']
FULL = '--full' in OPTS
BONES = argv or (['--tail'] if FULL else ['FootL', 'FootR', 'Spine'])
TAIL_BONES = ['JointRoot', 'Tail1', 'Tail2']
OUT = os.path.abspath(OPTS['--out']) if OPTS.get('--out') else os.path.join(ROOT, 'flight_pose_edit.json')
C = Matrix(((0, 1, 0, 0), (1, 0, 0, 0), (0, 0, -1, 0), (0, 0, 0, 1)))  # self-inverse


def eval_curve(segs, f):
    for sf, ef, kind, keys in segs:
        if f > ef and segs[-1][1] != ef:
            continue
        if kind == 'const' or len(keys) == 1:
            return keys[0][1]
        if f <= keys[0][0]:
            return keys[0][1]
        for (f0, v0, _, o0), (f1, v1, i1, _) in zip(keys, keys[1:]):
            if f0 <= f <= f1:
                if kind == 'step':
                    return v0
                d = f1 - f0
                t = (f - f0) / d if d else 0.0
                if kind == 'linear':
                    return v0 + (v1 - v0) * t
                t2, t3 = t * t, t * t * t
                return ((2 * t3 - 3 * t2 + 1) * v0 + (t3 - 2 * t2 + t) * d * o0
                        + (-2 * t3 + 3 * t2) * v1 + (t3 - t2) * d * i1)
        return keys[-1][1]
    return segs[-1][3][-1][1]


def game_local(arm, name):
    pb = arm.pose.bones[name]
    w = pb.matrix @ C
    return w if pb.parent is None else (pb.parent.matrix @ C).inverted() @ w


def bake(arm_name, cgfx_path, bones, sub=1):
    """{bone: {rx, ry, rz}} at `sub` keys per game frame, plus the conversion error on the bones not baked."""
    arm = bpy.data.objects[arm_name]
    anim = CGFX(cgfx_path).skeletal_anim('FallSlowly')
    frames = int(OPTS.get('--frames') or anim['frames'])
    sc = bpy.context.scene
    slots = ('rx', 'ry', 'rz')
    if FULL:  # every animated bone, every slot; the rest must sit at bind
        bones = [b for b in anim['bones'] if b in arm.pose.bones]
        slots += ('tx', 'ty', 'tz', 'sx', 'sy', 'sz')
        rest = [b for b in arm.pose.bones if b.name not in bones]
    out = {b: {k: [] for k in slots} for b in bones}
    worst, prev = 0.0, {}
    for i in range(frames * sub + 1):
        f = i / sub
        sc.frame_set(int(f) + 1, subframe=f - int(f))
        for b in bones:
            loc, q, scl = game_local(arm, b).decompose()
            e = q.to_euler('XYZ', prev[b]) if b in prev else q.to_euler('XYZ')
            prev[b] = e
            for k, v in zip(slots, (*e, *loc, *scl)):
                out[b][k].append(v)
        if FULL:
            for pb in rest:
                d = pb.matrix_basis
                assert d.to_quaternion().angle < 1e-3 and d.translation.length < 1e-3, \
                    pb.name + ' is posed but FallSlowly has no track for it'
        # conversion check: a bone that was not posed must give back the game's own rotation
        for chk, tr in anim['bones'].items():
            if chk in bones or chk in LEG_TUCK or chk not in arm.pose.bones:
                continue
            g = [tr.get(k) for k in ('rx', 'ry', 'rz')]
            if None in g:
                continue
            g = [x if isinstance(x, float) else eval_curve(x, float(f)) for x in g]
            q = Euler(g, 'XYZ').to_quaternion()
            worst = max(worst, game_local(arm, chk).to_quaternion().rotation_difference(q).angle)
    print(f'{arm_name}: conversion check, worst unposed-bone error {math.degrees(worst):.3f} deg')
    for b in bones:
        print(' ', b, 'frames 0-2 (deg)', {k: [round(math.degrees(x), 1) for x in out[b][k][:3]] for k in ('rx', 'ry', 'rz')})
    return frames, out


def main():
    body = [b for b in BONES if b != '--tail']
    frames, out = bake('TanookiMario', os.path.join(ROOT, 'MarioAnimation', 'MarioAnimation.bcmdl'), body)
    res = {'frames': frames, 'bones': out}
    if '--tail' in BONES:  # the propeller spin lives on the tail's own skeleton
        _, res['tail'] = bake('TanookiTail', os.path.join(
            ROOT, 'MarioRaccoonDogTailAnimation', 'MarioRaccoonDogTailAnimation.bcmdl'), TAIL_BONES, sub=1 if FULL else 4)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w'), indent=1)
    print('wrote', OUT)


main()
