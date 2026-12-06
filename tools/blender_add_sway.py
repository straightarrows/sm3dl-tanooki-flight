"""Take one frame of a pose edited in Blender and turn it into a looping idle with gentle limb sway.

Run:  blender -b re/anim/TanookiMario_Flutter.blend --python tools/blender_add_sway.py -- [base frame] [loop frames]
Every body bone gets the base frame's pose on every frame; SWAY bones also swing about Mario's
sideways axis (forward/back) around their own joint, so children follow their parents.
The tail action is left alone (its loop should divide the body loop). Saves over the opened file
(Blender keeps the previous save as .blend1).
"""
import math
import sys

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
BASE = int(argv[0]) if argv else 3
LOOP = int(argv[1]) if len(argv) > 1 else 48
SIDE = Vector((1, 0, 0))  # armature space = game space: +X is Mario's sideways axis

# bone: (degrees, phase as a fraction of the loop, speed multiple). Arms and legs swing opposite.
SWAY = {
    'ArmL1': (5, 0.00, 1), 'ArmL2': (4, 0.10, 1), 'HandL': (3, 0.18, 1),
    'ArmR1': (5, 0.50, 1), 'ArmR2': (4, 0.60, 1), 'HandR': (3, 0.68, 1),
    'LegL1': (4, 0.25, 1), 'LegL2': (5, 0.35, 1), 'FootL': (4, 0.45, 1),
    'LegR1': (4, 0.75, 1), 'LegR2': (5, 0.85, 1), 'FootR': (4, 0.95, 1),
    'Spine': (1.2, 0.00, 2), 'Head': (1.5, 0.12, 2),  # small breath-like bob, twice per loop
}


def fcurves(action):
    if hasattr(action, 'fcurves'):
        return list(action.fcurves)
    return [fc for layer in action.layers for strip in layer.strips
            for bag in strip.channelbags for fc in bag.fcurves]


def main():
    scene = bpy.context.scene
    body = bpy.data.objects['TanookiMario']
    scene.frame_set(BASE)
    base = {pb.name: (pb.matrix_basis.copy(), pb.matrix.to_3x3().normalized()) for pb in body.pose.bones}

    old = body.animation_data.action
    act = bpy.data.actions.new(old.name)
    old.name += '_old'
    body.animation_data.action = act
    for f in range(LOOP + 1):
        for pb in body.pose.bones:
            basis, arm_rot = base[pb.name]
            if pb.name in SWAY:
                deg, ph, mul = SWAY[pb.name]
                ang = math.radians(deg) * math.sin(2 * math.pi * (mul * f / LOOP + ph))
                axis = arm_rot.inverted() @ SIDE  # swing about the armature's sideways axis, in bone space
                basis = basis @ Matrix.Rotation(ang, 4, axis)
            pb.matrix_basis = basis
            for path in ('location', 'rotation_quaternion', 'scale'):
                pb.keyframe_insert(path, frame=f + 1, group=pb.name)
    bpy.data.actions.remove(old)

    for ob in bpy.data.objects:
        ad = ob.animation_data
        for fc in fcurves(ad.action) if ad and ad.action else []:
            if not any(m.type == 'CYCLES' for m in fc.modifiers):
                fc.modifiers.new('CYCLES')
    scene.frame_start, scene.frame_end = 1, LOOP  # frame LOOP+1 == frame 1
    bpy.ops.wm.save_mainfile()
    print('sway: base frame', BASE, 'loop', LOOP, 'saved', bpy.data.filepath)


main()
