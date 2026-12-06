"""Configure Clockwork discovery for the supported European 3D Land executable."""

import argparse
import shutil
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    shutil.copytree(args.upstream, args.output, dirs_exist_ok=True)
    discover = args.output / "discover.rs"
    source = discover.read_text(encoding="utf-8")
    anchor = "        d.add_entry(image.text.addr, false);"
    if source.count(anchor) != 1:
        raise ValueError("Unexpected Clockwork discovery source")
    source = source.replace(anchor, """        d.add_entry(image.text.addr, false);
        // 3D Land EUR's initializer at 0x003a0da4 walks signed, self-relative
        // pointers. The compiler emits no direct calls to these callbacks.
        let start = 0x003a0db4u32.wrapping_add(image.u32(0x003a0ddc).unwrap());
        let end = 0x003a0dbcu32.wrapping_add(image.u32(0x003a0de0).unwrap());
        assert_eq!((start, end), (0x003a0de4, 0x003a1784));
        for slot in (start..end).step_by(4) {
            let address = slot.wrapping_add(image.u32(slot).unwrap());
            assert!(address >= image.text.addr && address < start && address & 3 == 0);
            d.add_entry(address, false);
        }
        // The virtual call at 0x0021ea98 uses a method immediately before
        // a null slot in this table.
        let method = image.u32(0x003d9444).unwrap();
        assert_eq!(method, 0x0024dcf4);
        d.add_entry(method, false);
        // These helpers exist only in the patched European executable.
        if image.text.addr + image.text.size == 0x003a1fe0 {
            for address in [0x003a1eb0, 0x003a1ebc, 0x003a1ef4, 0x00473000] {
                d.add_entry(address, false);
            }
        }""")
    source = source.replace("        Op::Udf | Op::Bkpt(_) => Flow::Stop,",
                            "        Op::Udf | Op::Bkpt(_) if !conditional => Flow::Stop,")
    discover.write_text(source, encoding="utf-8")
    image = args.output / "image.rs"
    source = image.read_text(encoding="utf-8")
    anchor = '        addr >= self.text.addr && addr < self.text.addr + self.text.size'
    if source.count(anchor) != 1:
        raise ValueError('Unexpected Clockwork text range')
    image.write_text(source.replace(anchor, anchor + '\n            || (self.text.addr + self.text.size == 0x003a1fe0'
                                    '\n                && (0x00473000..0x004730a8).contains(&addr))'), encoding="utf-8")
    emitter = args.output / "emit.rs"
    source = emitter.read_text(encoding="utf-8")
    changes = {
        'pub fn fn_name(addr: u32) -> String {\n    format!("f_{addr:08x}")\n}': '''fn original_symbols() -> bool {
    static ORIGINAL: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *ORIGINAL.get_or_init(|| std::env::var_os("SM3DL_RECOMP_ORIGINAL").is_some())
}

pub fn fn_name(addr: u32) -> String {
    if original_symbols() { format!("orig_f_{addr:08x}") } else { format!("f_{addr:08x}") }
}''',
        '    write_if_changed(&out_dir.join("lookup.c"), lookup.as_bytes())?;':
            '''    if original_symbols() {
        lookup = lookup.replace("recomp_functions", "original_recomp_functions")
                       .replace("recomp_function_count", "original_recomp_function_count");
    }
    write_if_changed(&out_dir.join("lookup.c"), lookup.as_bytes())?;''',
    }
    for old, new in changes.items():
        if source.count(old) != 1:
            raise ValueError('Unexpected Clockwork emitter source')
        source = source.replace(old, new)
    instruction = '            let mut body = self.insn(f, insn, live[i], tables.get(&insn.addr).copied());'
    if source.count(instruction) != 1:
        raise ValueError('Unexpected Clockwork instruction emitter')
    source = source.replace(instruction, '''            // EUR reserve UI: at this branch the original code has already
            // checked the widget state. Accept the PC shortcut as an alternative
            // to the confirmed touch, then execute the original drop and UI update.
            if f.entry == 0x0035e738 && insn.addr == 0x0035e7e4 {
                assert_eq!(insn.raw, 0x0a000017);
                writeln!(out, "    {{ extern int sm3dl_take_reserve_command(void); if (sm3dl_take_reserve_command()) ctx->z = 0; }}").unwrap();
            }
            // Tanooki flight mod (src/mod_flight.cpp): P-meter from the ground move
            // controller, flight lift at the end of the shared air control.
            // testing: SM3DL_TEST_STAR_COINS adds star coins to the save slot once
            if insn.addr == 0x0025b754 {
                assert_eq!(insn.raw, 0xe1d404f0); // ldrsh r0, [r4, #64] (star coins)
                writeln!(out, "    {{ extern void sm3dl_test_star_coins(uint32_t); sm3dl_test_star_coins(ctx->r[4]); }}").unwrap();
            }
            // testing: SM3DL_TEST_STOCK refills the reserve slot (ButtonItemStock NoItem exe)
            if insn.addr == 0x0035e734 {
                assert_eq!(insn.raw, 0xe12fff1e); // bx lr
                writeln!(out, "    {{ extern void sm3dl_test_stock(Ctx *, uint32_t); sm3dl_test_stock(ctx, 0x{:08x}u); }}", insn.addr).unwrap();
            }
            if insn.addr == 0x0019f6ec {
                assert_eq!(insn.raw, 0xe2401001); // sub r1, r0, #1 (star timer)
                writeln!(out, "    {{ extern void sm3dl_star_tick(Ctx *); sm3dl_star_tick(ctx); }}").unwrap();
            }
            if insn.addr == 0x001bb300 {
                assert_eq!(insn.raw, 0xe594001c); // ldr r0, [r4, #28]
                writeln!(out, "    {{ extern void sm3dl_flight_ground(Ctx *, uint32_t); sm3dl_flight_ground(ctx, 0x{:08x}u); }}", insn.addr).unwrap();
            }
            if insn.addr == 0x00259134 || insn.addr == 0x00259164 {
                assert_eq!(insn.raw, 0xe28dd06c); // add sp, sp, #108
                writeln!(out, "    {{ extern void sm3dl_flight_air(uint32_t); sm3dl_flight_air(ctx->r[4]); }}").unwrap();
                writeln!(out, "    {{ extern void sm3dl_flight_anim_air(Ctx *, uint32_t); sm3dl_flight_anim_air(ctx, 0x{:08x}u); }}", insn.addr).unwrap();
            }
            // Flight anim: FallSlowly plays "Flight" while the flight window is open.
            if insn.addr == 0x001b8e80 {
                assert_eq!(insn.raw, 0xe58d2004); // str r2, [sp, #4] (anim name)
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_anim_start(uint32_t, uint32_t); ctx->r[2] = sm3dl_flight_anim_start(ctx->r[4], ctx->r[2]); }}").unwrap();
            }
            // Binds (goal pole, pipes, warps): rp::startBindPlayer entry resets the P-meter.
            if insn.addr == 0x002786ac {
                assert_eq!(insn.raw, 0xe92d4070); // push {r4, r5, r6, lr}
                writeln!(out, "    {{ extern void sm3dl_flight_bind(Ctx *, uint32_t); sm3dl_flight_bind(ctx, 0x{:08x}u); }}", insn.addr).unwrap();
            }
            // Autoscroll edge (FrameOutChecker execute, a frustum test failed):
            // push Mario back on screen instead of counting to the kill.
            if insn.addr == 0x0035ef54 {
                assert_eq!(insn.raw, 0xe5940064); // ldr r0, [r4, #100]
                writeln!(out, "    {{ extern void sm3dl_frame_out(Ctx *); sm3dl_frame_out(ctx); }}").unwrap();
            }
            // P-meter HUD: the counter layout is made at the end of PlayerActor init.
            if insn.addr == 0x00132688 {
                assert_eq!(insn.raw, 0xe28dd0a8); // add sp, sp, #168
                writeln!(out, "    {{ extern void sm3dl_hud_player_init(Ctx *, uint32_t); sm3dl_hud_player_init(ctx, 0x{:08x}u); }}", insn.addr).unwrap();
            }
            // Flight culling: ViewCtrlArea flags, SwitchKeepOnArea switches and
            // the per-actor draw distance. The game camera is left alone.
            if insn.addr == 0x001c2b04 {
                assert_eq!(insn.raw, 0xe3500001); // cmp r0, #1
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_view_keep(uint32_t); ctx->r[0] = sm3dl_flight_view_keep(ctx->r[0]); }}").unwrap();
            }
            if insn.addr == 0x001d7aec {
                assert_eq!(insn.raw, 0xe1a01000); // mov r1, r0
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_view_pos(uint32_t, uint32_t); ctx->r[0] = sm3dl_flight_view_pos(ctx->r[0], ctx->r[13]); }}").unwrap();
            }
            if insn.addr == 0x0026d3d0 {
                assert_eq!(insn.raw, 0xe1a09001); // mov r9, r1
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_switch_pos(uint32_t); ctx->r[1] = sm3dl_flight_switch_pos(ctx->r[1]); }}").unwrap();
            }
            if insn.addr == 0x0026d458 {
                assert_eq!(insn.raw, 0xe3500000); // cmp r0, #0 (box contains the position)
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_switch_keep(uint32_t, uint32_t); ctx->r[0] = sm3dl_flight_switch_keep(ctx->r[8], ctx->r[0]); }}").unwrap();
            }
            if insn.addr == 0x001d406c {
                assert_eq!(insn.raw, 0xe3500000); // cmp r0, #0
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_clip(uint32_t, uint32_t); ctx->r[0] = sm3dl_flight_clip(ctx->r[4], ctx->r[0]); }}").unwrap();
            }
            if insn.addr == 0x001d4068 {
                assert_eq!(insn.raw, 0xeb0574e2); // bl 0x3313f8
                writeln!(out, "    {{ extern uint32_t sm3dl_flight_clip_far(uint32_t, uint32_t, uint32_t); extern float sm3dl_flight_clip_radius(float); ctx->r[2] = sm3dl_flight_clip_far(ctx->r[2], ctx->r[0], ctx->r[1]); set_f32(ctx, 0, sm3dl_flight_clip_radius(get_f32(ctx, 0))); }}").unwrap();
            }
''' + instruction + '''
            // TitleScene enters here after its assets and save data are ready.
            // Z is still the result of the preceding nerve comparison: clear
            // means the player explicitly opened StreetPass from the title.
            // On startup, let the original state machine finish the offline
            // path without visiting the welcome/opt-in dialogue states.
            if insn.addr == 0x00125b1c {
                assert_eq!(insn.raw, 0xe12fff31); // BLX r1: begin StreetPass setup
                body = "    { uint32_t target = ctx->r[1]; ctx->r[14] = 0x00125b20u; if (ctx->z) { ctx->r[1] = 0x003f19e8u; target = 0x00280610u; } recomp_call_indirect(ctx, target); }\\n".into();
            }
''')
    emitter.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
