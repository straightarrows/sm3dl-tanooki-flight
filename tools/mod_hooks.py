"""Tanooki flight mod hook sites: the one table both builds read.

PC (tools/prepare_recompiler.py): each hook's `call` C code is emitted into the recompiled function
just before the hooked instruction, after `assert_eq!(insn.raw, raw)` checks the game code.
3DS (tools/sm3dl_patcher.py --target 3ds): the instruction is replaced by a branch to a trampoline that
saves the registers into a Ctx frame, runs the same `call` code, restores them, then executes the
original instruction. Handlers live in src/mod_flight.cpp.

Fields:
  addrs     guest addresses (code.bin is loaded at 0x100000); same raw word and call at each
  raw, asm  the original instruction word and its disassembly
  call      C statements run before the instruction, written against `Ctx *ctx` (ctx->r[], ctx->z,
            get_f32/set_f32, recomp_call_indirect); one string per line in the generated code
  platforms {'pc', '3ds'}; test-only hooks are 'pc' only
  comment   lines placed above the hook in the generated code
"""

PC, BOTH = frozenset({'pc'}), frozenset({'pc', '3ds'})


def hook(addrs, raw, asm, call, platforms=BOTH, comment=()):
    return {'addrs': list(addrs), 'raw': raw, 'asm': asm, 'call': list(call),
            'platforms': platforms, 'comment': list(comment)}


HOOKS = [
    # testing only: give star coins / refill the reserve slot (env vars on PC)
    hook([0x0025b754], 0xe1d404f0, 'ldrsh r0, [r4, #64] (star coins)',
         ['extern void sm3dl_test_star_coins(uint32_t); sm3dl_test_star_coins(ctx->r[4]);'], PC,
         ['Tanooki flight mod (src/mod_flight.cpp): P-meter from the ground move',
          'controller, flight lift at the end of the shared air control.',
          'testing: SM3DL_TEST_STAR_COINS adds star coins to the save slot once']),
    hook([0x0035e734], 0xe12fff1e, 'bx lr',
         ['extern void sm3dl_test_stock(Ctx *, uint32_t); sm3dl_test_stock(ctx, {addr});'], PC,
         ['testing: SM3DL_TEST_STOCK refills the reserve slot (ButtonItemStock NoItem exe)']),
    # gameplay
    hook([0x0019f6ec], 0xe2401001, 'sub r1, r0, #1 (star timer)',
         ['extern void sm3dl_star_tick(Ctx *); sm3dl_star_tick(ctx);']),
    hook([0x001bb300], 0xe594001c, 'ldr r0, [r4, #28]',
         ['extern void sm3dl_flight_ground(Ctx *, uint32_t); sm3dl_flight_ground(ctx, {addr});']),
    hook([0x00259134, 0x00259164], 0xe28dd06c, 'add sp, sp, #108',
         ['extern void sm3dl_flight_air(uint32_t); sm3dl_flight_air(ctx->r[4]);',
          'extern void sm3dl_flight_anim_air(Ctx *, uint32_t); sm3dl_flight_anim_air(ctx, {addr});']),
    hook([0x001b8e80], 0xe58d2004, 'str r2, [sp, #4] (anim name)',
         ['extern uint32_t sm3dl_flight_anim_start(uint32_t, uint32_t); '
          'ctx->r[2] = sm3dl_flight_anim_start(ctx->r[4], ctx->r[2]);'],
         comment=['Flight anim: FallSlowly plays "Flight" while the flight window is open.']),
    hook([0x002786ac], 0xe92d4070, 'push {r4, r5, r6, lr}',
         ['extern void sm3dl_flight_bind(Ctx *, uint32_t); sm3dl_flight_bind(ctx, {addr});'],
         comment=['Binds (goal pole, pipes, warps): rp::startBindPlayer entry resets the P-meter.']),
    hook([0x0035ef54], 0xe5940064, 'ldr r0, [r4, #100]',
         ['extern void sm3dl_frame_out(Ctx *); sm3dl_frame_out(ctx);'],
         comment=['Autoscroll edge (FrameOutChecker execute, a frustum test failed):',
                  'push Mario back on screen instead of counting to the kill.']),
    hook([0x00132688], 0xe28dd0a8, 'add sp, sp, #168',
         ['extern void sm3dl_hud_player_init(Ctx *, uint32_t); sm3dl_hud_player_init(ctx, {addr});'],
         comment=['P-meter HUD: the counter layout is made at the end of PlayerActor init.']),
    hook([0x0032153c], 0xe1a04000, 'mov r4, r0 (PauseMenuLayoutActor exeSelect)',
         ['extern void sm3dl_pause_select(Ctx *, uint32_t); sm3dl_pause_select(ctx, {addr});'],
         comment=['P-sound icon: shown and tapped on the in-level pause menu bottom screen.']),
    hook([0x00180a28], 0xe1a04000, 'mov r4, r0 (CameraArea found for the player)',
         ['extern uint32_t sm3dl_flight_camera_area(uint32_t, uint32_t); '
          'ctx->r[0] = sm3dl_flight_camera_area(ctx->r[0], ctx->r[5]);'],
         comment=['Camera zone: above the top of every CameraArea box in flight, keep the current one.']),
    hook([0x001c2b04], 0xe3500001, 'cmp r0, #1',
         ['extern uint32_t sm3dl_flight_view_keep(uint32_t); ctx->r[0] = sm3dl_flight_view_keep(ctx->r[0]);'],
         comment=['Flight culling: ViewCtrlArea flags, SwitchKeepOnArea switches and',
                  'the per-actor draw distance.']),
    hook([0x001d7aec], 0xe1a01000, 'mov r1, r0',
         ['extern uint32_t sm3dl_flight_view_pos(uint32_t, uint32_t); '
          'ctx->r[0] = sm3dl_flight_view_pos(ctx->r[0], ctx->r[13]);']),
    hook([0x0026d3d0], 0xe1a09001, 'mov r9, r1',
         ['extern uint32_t sm3dl_flight_switch_pos(uint32_t); ctx->r[1] = sm3dl_flight_switch_pos(ctx->r[1]);']),
    hook([0x0026d458], 0xe3500000, 'cmp r0, #0 (box contains the position)',
         ['extern uint32_t sm3dl_flight_switch_keep(uint32_t, uint32_t); '
          'ctx->r[0] = sm3dl_flight_switch_keep(ctx->r[8], ctx->r[0]);']),
    hook([0x001d406c], 0xe3500000, 'cmp r0, #0',
         ['extern uint32_t sm3dl_flight_clip(uint32_t, uint32_t); ctx->r[0] = sm3dl_flight_clip(ctx->r[4], ctx->r[0]);']),
    hook([0x001d4068], 0xeb0574e2, 'bl 0x3313f8',
         ['extern uint32_t sm3dl_flight_clip_far(uint32_t, uint32_t, uint32_t); '
          'extern float sm3dl_flight_clip_radius(float); '
          'ctx->r[2] = sm3dl_flight_clip_far(ctx->r[2], ctx->r[0], ctx->r[1]); '
          'set_f32(ctx, 0, sm3dl_flight_clip_radius(get_f32(ctx, 0)));']),
]


# Game versions. Addresses in this file and in src/mod_flight.cpp are the European game's. The USA
# game's code is the same with everything from 0x110000 on 8 bytes lower (the same instruction words;
# read-only data and data keep their addresses), checked for every address the mod uses.
REGIONS = {
    'eur': {'name': 'Europe', 'product': 'CTR-P-AREP', 'title': '0004000000053F00', 'text_shift': 0,
            'text_size': 0x2a1784},
    'usa': {'name': 'USA', 'product': 'CTR-P-AREE', 'title': '0004000000054000', 'text_shift': 8,
            'text_size': 0x2a177c},
}


def game_addr(addr, region):
    """A European game-code address in the given version of the game."""
    return addr - REGIONS[region]['text_shift'] if 0x110000 <= addr < 0x3a2000 else addr


def hooks_for(platform, region='eur'):
    return [dict(h, addrs=[game_addr(a, region) for a in h['addrs']])
            for h in HOOKS if platform in h['platforms']]


def rust_hooks(indent=' ' * 12):
    """The Rust lines prepare_recompiler.py puts into the Clockwork instruction emitter."""
    out = []
    for h in HOOKS:
        out += [f'{indent}// {c}' for c in h['comment']]
        cond = ' || '.join(f'insn.addr == 0x{a:08x}' for a in h['addrs'])
        out.append(f'{indent}if {cond} {{')
        out.append(f'{indent}    assert_eq!(insn.raw, 0x{h["raw"]:08x}); // {h["asm"]}')
        for c in h['call']:
            uses_addr = '{addr}' in c
            c = c.replace('{', '{{').replace('}', '}}').replace('{{addr}}', '0x{:08x}u')
            line = f'"    {{{{ {c} }}}}"'
            out.append(f'{indent}    writeln!(out, {line}{", insn.addr" if uses_addr else ""}).unwrap();')
        out.append(f'{indent}}}')
    return '\n'.join(out) + '\n'
