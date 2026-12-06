"""Build a .blend with Tanooki Mario (body + tail), rigged, with an animation from the game.

Run:  blender -b --python tools/blender_fallslowly.py -- [anim name] [out.blend]
Anim name 'Flight' is FallSlowly with the legs tucked back (see LEG_TUCK) instead of the flutter kick.
Anim name 'Flutter' is SMB3-style: still neutral body, arms down, only the tail flaps (see FLUTTER_*).
Reads the extracted CGFX files under re/anim (see tools/szs_extract.py).
"""
import math
import os
import sys

import bpy
from mathutils import Euler, Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cgfx import CGFX  # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, '..', 're', 'anim'))
argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
ANIM = argv[0] if argv else 'FallSlowly'
OUT = argv[1] if len(argv) > 1 else os.path.join(ROOT, f'TanookiMario_{ANIM}.blend')
BASE = 'FallSlowly' if ANIM == 'Flight' else ANIM
TAIL_PARENT = 'Hip'

# Flight leg pose: see tools/flight_pose.py (also used for the game data)
from flight_pose import LEG_TUCK, phase, value  # noqa: E402

BODY = CGFX(os.path.join(ROOT, 'MarioRaccoonDog', 'MarioRaccoonDog.bcmdl'))
TAIL = CGFX(os.path.join(ROOT, 'MarioRaccoonDogTail', 'MarioRaccoonDogTail.bcmdl'))
BODY_ANIM = CGFX(os.path.join(ROOT, 'MarioAnimation', 'MarioAnimation.bcmdl'))
TAIL_ANIM = CGFX(os.path.join(ROOT, 'MarioRaccoonDogTailAnimation', 'MarioRaccoonDogTailAnimation.bcmdl'))

# CGFX bones point down their local X; Blender bones down Y. Bone matrix = world @ C.
C = Matrix(((0, 1, 0, 0), (1, 0, 0, 0), (0, 0, -1, 0), (0, 0, 0, 1)))


def m34(rows):
    return Matrix([rows[0], rows[1], rows[2], [0, 0, 0, 1]])


def trs(t, r, s):
    return Matrix.Translation(t) @ Euler(r, 'XYZ').to_matrix().to_4x4() @ Matrix.Diagonal((*s, 1))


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


def anim_local(bone, track, f):
    """Bone local matrix at frame f: animated slots, bind values elsewhere."""
    bind = {'sx': bone['scale'][0], 'sy': bone['scale'][1], 'sz': bone['scale'][2],
            'rx': bone['rot'][0], 'ry': bone['rot'][1], 'rz': bone['rot'][2],
            'tx': bone['trans'][0], 'ty': bone['trans'][1], 'tz': bone['trans'][2]}
    v = {}
    for k, b in bind.items():
        x = track.get(k, b) if track else b
        v[k] = x if isinstance(x, float) else x(f) if callable(x) else eval_curve(x, f)
    return trs((v['tx'], v['ty'], v['tz']), (v['rx'], v['ry'], v['rz']), (v['sx'], v['sy'], v['sz']))


def tuck_legs(tracks, frames):
    """Replace the leg tracks with the LEG_TUCK pose (keeps every other bone's motion)."""
    tracks = dict(tracks)
    for name, slots in LEG_TUCK.items():
        t = dict(tracks.get(name, {}))
        for k, (mean, sway) in slots.items():
            t[k] = (lambda f, m=mean, a=sway, p=phase(name): value(m, a, p, f, frames))
        tracks[name] = t
    return tracks


# 'Flutter' (SMB3-style slow fall, like the raccoon flutter sprite): body held still mid-stride,
# elbows bent ~90 deg with the fists forward at the sides, only the tail flaps up and down.
# Directions are body game space (Y up, Mario faces +Z, +X = his left); the right arm mirrors X.
FLUTTER_FRAMES = 12                          # one tail flap per loop (60 fps)
FLUTTER_UPPER_ARM = (0.22, -0.95, -0.15)     # left upper arm: down at the side, elbow a bit back
FLUTTER_FOREARM = (0.12, 0.05, 1.0)          # left forearm: forward, so the elbow is ~90 deg
# leg degrees added to bind: thigh rz + forward, knee rz - bends the shin back, foot rz 90 flat
FLUTTER_LEG = {'LegL1': {'rz': 35}, 'LegL2': {'rz': -55}, 'FootL': {'rz': 20},   # front leg
               'LegR1': {'rz': -30}, 'LegR2': {'rz': -40}, 'FootR': {'rz': 45}}  # back leg, toes pointed
FLUTTER_TAIL = {'base': 10, 'amp': 35, 'tip_amp': 22, 'tip_lag': 0.9}  # degrees (+ = up), radians


def flutter_body(bones, world):
    idx = {b['name']: i for i, b in enumerate(bones)}
    tracks = {}
    for side, sx in (('L', 1), ('R', -1)):
        parent = world[bones[idx[f'Arm{side}1']]['parent']].to_3x3().normalized()
        for name, d in ((f'Arm{side}1', FLUTTER_UPPER_ARM), (f'Arm{side}2', FLUTTER_FOREARM)):
            bind = world[idx[name]].to_3x3().normalized()
            if name.endswith('2'):  # forearm starts from the posed upper arm (straight elbow)
                bind = parent @ (world[idx[f'Arm{side}1']].to_3x3().normalized().inverted() @ bind)
            want = Vector((d[0] * sx, d[1], d[2])).normalized()
            rot = bind.col[0].rotation_difference(want).to_matrix() @ bind  # minimal turn = hinge
            tracks[name] = dict(zip(('rx', 'ry', 'rz'), (parent.inverted() @ rot).to_euler('XYZ')))
            parent = rot
    for name, slots in FLUTTER_LEG.items():
        b = bones[idx[name]]
        tracks[name] = {k: b['rot']['xyz'.index(k[1])] + math.radians(v) for k, v in slots.items()}
    return tracks


def flutter_tail(tbones, tworld, hip_world):
    """Tail1 flaps about Mario's sideways axis; Tail2 follows a little later (whip)."""
    idx = {b['name']: i for i, b in enumerate(tbones)}
    hip = hip_world.to_3x3().normalized()  # tail space -> body space (tail rides on Hip)
    w = 2 * math.pi / FLUTTER_FRAMES
    t = FLUTTER_TAIL
    per = {'Tail1': [], 'Tail2': []}
    for f in range(FLUTTER_FRAMES + 1):
        a1 = math.radians(t['base'] + t['amp'] * math.sin(w * f))
        a2 = a1 + math.radians(t['tip_amp'] * math.sin(w * f - t['tip_lag']))
        prev = tworld[idx['JointRoot']].to_3x3().normalized()
        for name, ang in (('Tail1', a1), ('Tail2', a2)):
            bind = hip @ tworld[idx[name]].to_3x3().normalized()
            want = hip.inverted() @ Matrix.Rotation(ang, 3, 'X') @ bind  # +X rotation lifts a backward tail
            per[name].append((prev.inverted() @ want).to_euler('XYZ'))
            prev = want
    return {name: {k: (lambda f, e=eul, j=j: e[int(round(f)) % len(e)][j])
                   for j, k in enumerate(('rx', 'ry', 'rz'))}
            for name, eul in per.items()}


def build_armature(name, cg, model):
    bones = cg.skeleton(model)
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    # the stored world matrices are not reliable: rebuild them from the local TRS chain
    world = []
    for b in bones:
        loc = trs(b['trans'], b['rot'], b['scale'])
        world.append(loc if b['parent'] < 0 else world[b['parent']] @ loc)
    for i, b in enumerate(bones):
        eb = arm.edit_bones.new(b['name'])
        kids = [j for j, c in enumerate(bones) if c['parent'] == i]
        length = max((world[j].translation - world[i].translation).length for j in kids) if kids else 6.0
        eb.head = (0, 0, 0)
        eb.tail = (0, max(length, 3.0), 0)
        eb.matrix = world[i] @ C
        if b['parent'] >= 0:
            eb.parent = arm.edit_bones[bones[b['parent']]['name']]
    bpy.ops.object.mode_set(mode='OBJECT')
    return obj, bones, world


def build_meshes(arm_obj, cg, model, bones, world):
    import struct
    objs = []
    merged = {}
    for s in cg.shapes(model):  # submeshes of one shape share its vertex buffer
        m = merged.setdefault(s['name'], dict(s, faces=[], face_pal=[]))
        m['faces'] += s['faces']
        m['face_pal'] += [(s['palette'], s['skinning'])] * len(s['faces'])
    for s in merged.values():
        v = s['verts']
        pos, nrm = v[0], v.get(1)
        n = len(pos)
        bidx, bw = v.get(7), v.get(8)
        owner = [None] * n
        for (a, b, c), ps in zip(s['faces'], s['face_pal']):
            for k in (a, b, c):
                if owner[k] is None:
                    owner[k] = ps
        verts, weights = [], []
        for i in range(n):
            pal, skin = owner[i] or s['face_pal'][0]
            p = Vector(pos[i]) + Vector(s['pos_offset'])
            if skin != 2:  # rigid / none: vertex is in its bone's space
                j = pal[int(bidx[i][0])] if bidx else pal[0]
                p = world[j] @ p
                weights.append({j: 1.0})
            else:
                w = {}
                for k, ix in enumerate(bidx[i]):
                    wt = bw[i][k] if bw and k < len(bw[i]) else (1.0 if k == 0 else 0.0)
                    if wt > 0:
                        j = pal[int(ix)]
                        w[j] = w.get(j, 0) + wt
                weights.append(w)
            verts.append(p)
        me = bpy.data.meshes.new(s['name'])
        me.from_pydata([tuple(p) for p in verts], [], [tuple(f) for f in s['faces']])
        me.update()
        if 4 in v:
            uv = me.uv_layers.new(name='UVMap')
            for loop in me.loops:
                u = v[4][loop.vertex_index]
                uv.data[loop.index].uv = (u[0], u[1])
        if 3 in v:
            col = me.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')
            for loop in me.loops:
                c = v[3][loop.vertex_index]
                col.data[loop.index].color = (c[0], c[1], c[2], c[3] if len(c) > 3 else 1.0)
        for poly in me.polygons:
            poly.use_smooth = True
        mat = bpy.data.materials.get(s['material']) or bpy.data.materials.new(s['material'])
        me.materials.append(mat)
        ob = bpy.data.objects.new(s['name'], me)
        bpy.context.scene.collection.objects.link(ob)
        ob.parent = arm_obj
        groups = {}
        for i, w in enumerate(weights):
            for j, wt in w.items():
                g = groups.get(j) or ob.vertex_groups.new(name=bones[j]['name'])
                groups[j] = g
                g.add([i], wt, 'REPLACE')
        mod = ob.modifiers.new('Armature', 'ARMATURE')
        mod.object = arm_obj
        objs.append(ob)
    return objs


def animate(arm_obj, bones, world, tracks, frames, action_name):
    rest = [w @ C for w in world]
    arm_obj.animation_data_create()
    act = bpy.data.actions.new(action_name)
    arm_obj.animation_data.action = act
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = 'QUATERNION'
    for f in range(int(frames) + 1):
        animw = []
        for i, b in enumerate(bones):
            loc = anim_local(b, tracks.get(b['name']), float(f))
            animw.append(loc if b['parent'] < 0 else animw[b['parent']] @ loc)
        for i, b in enumerate(bones):
            if b['name'] not in tracks and not any(bones[k]['name'] in tracks for k in range(len(bones))):
                continue
            pose = animw[i] @ C
            if b['parent'] >= 0:
                p = b['parent']
                basis = (rest[p].inverted() @ rest[i]).inverted() @ ((animw[p] @ C).inverted() @ pose)
            else:
                basis = rest[i].inverted() @ pose
            pb = arm_obj.pose.bones[b['name']]
            pb.matrix_basis = basis
            for path in ('location', 'rotation_quaternion', 'scale'):
                pb.keyframe_insert(path, frame=f + 1, group=b['name'])
    return act


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    body_model = BODY.section(0)[0][1]
    tail_model = TAIL.section(0)[0][1]

    body, bbones, bworld = build_armature('TanookiMario', BODY, body_model)
    build_meshes(body, BODY, body_model, bbones, bworld)
    tail, tbones, tworld = build_armature('TanookiTail', TAIL, tail_model)
    build_meshes(tail, TAIL, tail_model, tbones, tworld)

    if ANIM == 'Flutter':
        frames = FLUTTER_FRAMES
        animate(body, bbones, bworld, flutter_body(bbones, bworld), frames, ANIM)
        hip = bworld[[b['name'] for b in bbones].index(TAIL_PARENT)]
        animate(tail, tbones, tworld, flutter_tail(tbones, tworld, hip), frames, f'{ANIM}_Tail')
    else:
        a_body = BODY_ANIM.skeletal_anim(BASE)
        btracks = a_body['bones']
        if ANIM == 'Flight':
            btracks = tuck_legs(btracks, a_body['frames'])
        animate(body, bbones, bworld, btracks, a_body['frames'], f'{ANIM}')
        frames = a_body['frames']
    if ANIM != 'Flutter' and BASE in dict(TAIL_ANIM.section(9)):
        a_tail = TAIL_ANIM.skeletal_anim(BASE)
        animate(tail, tbones, tworld, a_tail['bones'], a_tail['frames'], f'{ANIM}_Tail')
        frames = max(frames, a_tail['frames'])

    # tail rides on the body's TAIL_PARENT bone (game units, Y up)
    tail.parent = body
    tail.parent_type = 'BONE'
    tail.parent_bone = TAIL_PARENT
    pb = body.data.bones[TAIL_PARENT]
    tail.matrix_parent_inverse = Matrix()
    # bone parenting puts the child at the bone's tail in bone space; undo both offsets
    tail.matrix_basis = (Matrix.Translation((0, -pb.length, 0)) @ C.inverted())

    # Y-up game units -> Z-up, 1 unit = 1 cm
    body.rotation_euler = (math.pi / 2, 0, 0)
    body.scale = (0.01, 0.01, 0.01)

    scene.frame_start, scene.frame_end = 1, int(frames) + 1
    scene.render.fps = 60
    for ob in (body, tail):
        ad = ob.animation_data
        if ad and ad.action:
            for fc in getattr(ad.action, 'fcurves', []):
                fc.modifiers.new('CYCLES')
    bpy.ops.wm.save_as_mainfile(filepath=OUT)
    print('saved', OUT)


main()
