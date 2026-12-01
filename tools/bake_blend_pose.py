"""Bake bones posed in Blender into game-space per-frame values for tools/build_flight_anim.py.

Run:  blender -b re/anim/TanookiMario_Flightedit.blend --python tools/bake_blend_pose.py -- [bone ...]
Default bones: FootL FootR Spine. Add --tail to also bake the tail (JointRoot Tail1 Tail2) into 'tail'. Writes re/anim/flight_pose_edit.json:
  {bone: {'rx': [radians at game frame 0..N], 'ry': [...], 'rz': [...]}}
Game frame f is Blender frame f + 1 (see tools/blender_fallslowly.py). Also checks the conversion
against the game's own FallSlowly data on bones that were not posed.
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
BONES = argv or ['FootL', 'FootR', 'Spine']
TAIL_BONES = ['JointRoot', 'Tail1', 'Tail2']
OUT = os.path.join(ROOT, 'flight_pose_edit.json')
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
    frames = int(anim['frames'])
    sc = bpy.context.scene
    out = {b: {'rx': [], 'ry': [], 'rz': []} for b in bones}
    worst, prev = 0.0, {}
    for i in range(frames * sub + 1):
        f = i / sub
        sc.frame_set(int(f) + 1, subframe=f - int(f))
        for b in bones:
            m = game_local(arm, b)
            e = m.to_euler('XYZ', prev[b]) if b in prev else m.to_euler('XYZ')
            prev[b] = e
            for k, v in zip(('rx', 'ry', 'rz'), e):
                out[b][k].append(v)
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
        print(' ', b, 'frames 0-2 (deg)', {k: [round(math.degrees(x), 1) for x in out[b][k][:3]] for k in out[b]})
    return frames, out


def main():
    body = [b for b in BONES if b != '--tail']
    frames, out = bake('TanookiMario', os.path.join(ROOT, 'MarioAnimation', 'MarioAnimation.bcmdl'), body)
    res = {'frames': frames, 'bones': out}
    if '--tail' in BONES:  # the propeller spin lives on the tail's own skeleton
        _, res['tail'] = bake('TanookiTail', os.path.join(
            ROOT, 'MarioRaccoonDogTailAnimation', 'MarioRaccoonDogTailAnimation.bcmdl'), TAIL_BONES, sub=4)
    json.dump(res, open(OUT, 'w'), indent=1)
    print('wrote', OUT)


main()
