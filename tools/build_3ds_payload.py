"""Build the 3DS code patch of the Tanooki flight mod into mod/3ds/ (developer step).

    python tools/build_3ds_payload.py

Compiles src/mod_flight.cpp (with SM3DL_3DS) and src/mod_3ds/support.c for the 3DS CPU with the
portable LLVM (build/p/llvm), plus code generated from tools/mod_hooks.py:
  - one trampoline per hook site: saves the registers into a Ctx frame, runs the hook's `call` code,
    restores them, runs the original instruction, and returns to the next one
  - a loader at LOADER_ADDR (the unused tail of the game's text pages), entered from the first
    instruction at 0x100000: svcControlProcessMemory makes the payload pages executable, then the
    original `bl` runs

The payload is linked at PAYLOAD_BASE, the first page after the game's .bss. tools/sm3dl_patcher.py
--target 3ds places it (it is our own code only) into the player's code.bin and exheader.

One payload per game version (tools/mod_hooks.py REGIONS; the USA build compiles with
SM3DL_TEXT_SHIFT, see src/mod_platform.h).

Output: mod/3ds/<eur|usa>/payload.bin, loader.bin, payload.json
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import mod_hooks  # noqa: E402

LLVM = ROOT / 'build' / 'p' / 'llvm' / 'bin'
OUT = ROOT / 'mod' / '3ds'
WORK = ROOT / 'build' / '3ds'

PAYLOAD_BASE = 0x432000   # page after .bss (data 0x3e1000 + 0x129d4, bss 0x3d684 -> 0x431058)
LOADER_ADDR = 0x3a1800    # text is 0x2a1784 bytes in 0x2a2 pages: the rest of the last page is free
ENTRY = 0x100000          # `bl 0x100024`, the first instruction of the game
ENTRY_RAW = 0xeb000007

CFLAGS = ['--target=armv6k-none-eabi', '-mcpu=mpcore', '-mfloat-abi=hard', '-mfpu=vfpv2', '-marm',
          '-Os', '-ffreestanding', '-fno-pic', '-ffunction-sections', '-fdata-sections',
          '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-math-errno',
          '-fno-stack-protector', '-Wall', '-Wno-unused-function', '-Wno-unused-variable',
          '-I', str(ROOT / 'src')]
CXXFLAGS = ['-x', 'c++', '-std=c++17', '-fno-exceptions', '-fno-rtti', '-fno-threadsafe-statics',
            '-DSM3DL_3DS', '-Wno-unused-but-set-variable']
# SM3DS_DIAG=1: hardware test build into mod/3ds-diag/: counts the hook calls and stops the game
# 25 s after the first one with a snapshot on the stack (see diag_stop in src/mod_flight.cpp)
DIAG = os.environ.get('SM3DS_DIAG') == '1'
if DIAG:
    CFLAGS.append('-DSM3DS_DIAG')
    OUT = ROOT / 'mod' / '3ds-diag'
    WORK = ROOT / 'build' / '3ds-diag'


ABS = set()  # absolute branch targets, defined in the linker script (the assembler would take a number as an offset)


def at(target):
    ABS.add(target)
    return f'abs_{target:08x}'


def branch_target(addr, raw):
    off = raw & 0xffffff
    if off & 0x800000:
        off -= 0x1000000
    return addr + 8 + off * 4


def relocated(addr, raw, asm):
    """The original instruction as it runs from the trampoline."""
    cond, op = raw >> 28, (raw >> 25) & 7
    if op == 0b101:
        if cond != 0xe or not raw & (1 << 24):
            raise ValueError(f'{addr:#x}: only unconditional bl can be moved ({asm})')
        return f'    bl {at(branch_target(addr, raw))}'
    if (raw >> 16) & 15 == 15 or (raw >> 12) & 15 == 15:
        raise ValueError(f'{addr:#x}: uses pc, cannot be moved as is ({asm})')
    return f'    .word {raw:#010x} @ {asm}'


def tramp_asm(addr, raw, asm):
    """Ctx frame (src/mod_3ds/ctx.h): r[16] at 0, cpsr 64, fpscr 68, s0-s15 72; 136 = saved sp."""
    return f'''
    .section .text.tramp_{addr:08x}, "ax"
    .global tramp_{addr:08x}
    .type tramp_{addr:08x}, %function
tramp_{addr:08x}:
    push {{r0, r1}}
    mov r0, sp
    sub sp, sp, #144
    bic sp, sp, #7
    str r0, [sp, #136]
    stmia sp, {{r0-r12}}
    ldr r1, [r0]
    str r1, [sp]
    ldr r1, [r0, #4]
    str r1, [sp, #4]
    add r1, r0, #8
    str r1, [sp, #52]
    str lr, [sp, #56]
    ldr r1, ={addr:#x}
    str r1, [sp, #60]
    mrs r1, apsr
    str r1, [sp, #64]
    vmrs r1, fpscr
    str r1, [sp, #68]
    add r1, sp, #72
    vstmia r1, {{s0-s15}}
    mov r0, sp
    bl sm3ds_hook_{addr:08x}
    add r1, sp, #72
    vldmia r1, {{s0-s15}}
    ldr r1, [sp, #68]
    vmsr fpscr, r1
    ldr r1, [sp, #64]
    msr APSR_nzcvqg, r1
    ldr lr, [sp, #56]
    ldr r0, [sp, #136]
    ldr r1, [sp]
    str r1, [r0]
    ldr r1, [sp, #4]
    str r1, [r0, #4]
    add r1, sp, #8
    ldmia r1, {{r2-r12}}
    mov sp, r0
    pop {{r0, r1}}
{relocated(addr, raw, asm)}
    b {at(addr + 4)}
    .ltorg
'''


LOADER_ASM = f'''
    .section .loader, "ax"
    .global sm3ds_loader
    .type sm3ds_loader, %function
@ entered from {ENTRY:#x} instead of `bl {branch_target(ENTRY, ENTRY_RAW):#x}`
sm3ds_loader:
    push {{r0-r5, lr}}
    ldr r1, =0xffff8001
    svc 0x27                        @ svcDuplicateHandle(&out, CUR_PROCESS_HANDLE) -> r1
    ldr r2, =sm3ds_diag
    str r0, [r2]                    @ results kept for the SM3DS_DIAG test build
    cmp r0, #0
    bne 1f
    mov r0, r1                      @ this process
    push {{r0}}
    ldr r1, =__payload_start
    mov r2, r1
    ldr r3, =__payload_prot_size
    mov r4, #6                      @ MEMOP_PROT
    mov r5, #7                      @ read, write, execute
    svc 0x70                        @ svcControlProcessMemory
    ldr r1, =sm3ds_diag
    str r0, [r1, #4]
    pop {{r0}}
    svc 0x23                        @ svcCloseHandle
1:
    pop {{r0-r5, lr}}
    ldr lr, ={ENTRY + 4:#x}
    b {at(branch_target(ENTRY, ENTRY_RAW))}
    .ltorg
'''

LINKER = '''
ENTRY(sm3ds_loader)
{abs}
SECTIONS {{
  .loader {LOADER_ADDR:#x} : {{ KEEP(*(.loader)) }}
  . = {PAYLOAD_BASE:#x};
  __payload_start = .;
  .text : {{ KEEP(*(.text.tramp_*)) *(.text .text.*) }}
  .rodata : {{ *(.rodata .rodata.*) }}
  .data : {{ *(.data .data.*) }}
  . = ALIGN(8);
  __bss_start = .;
  .bss (NOLOAD) : {{ *(.bss .bss.* COMMON) }}
  . = ALIGN(8);
  __bss_end = .;
  __payload_prot_size = ALIGN(__bss_start - __payload_start, 0x1000);
  /DISCARD/ : {{ *(.ARM.exidx*) *(.ARM.extab*) *(.comment) *(.note*) *(.ARM.attributes) }}
}}
'''


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode or r.stderr.strip():
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
    if r.returncode:
        raise SystemExit(f'failed: {Path(cmd[0]).name}')
    return r.stdout


def build(region):
    shift = mod_hooks.REGIONS[region]['text_shift']
    if LOADER_ADDR < 0x100000 + mod_hooks.REGIONS[region]['text_size']:
        raise SystemExit('the loader would overwrite game code')
    work, out = WORK / region, OUT / region
    hooks = [(a, h) for h in mod_hooks.hooks_for('3ds', region) for a in h['addrs']]
    ABS.clear()
    at(branch_target(ENTRY, ENTRY_RAW))  # the loader's (same in every version)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    asm = ['    .syntax unified', '    .arm', '    .fpu vfpv2', LOADER_ASM]
    c = ['/* generated by tools/build_3ds_payload.py from tools/mod_hooks.py */',
         '#include "mod_3ds/ctx.h"']
    if DIAG:
        c += ['extern unsigned sm3ds_hook_count[16];', 'void sm3ds_diag_tick(void);']
    for n, (addr, h) in enumerate(hooks):
        asm.append(tramp_asm(addr, h['raw'], h['asm']))
        body = [line.replace('{addr}', f'0x{addr:08x}u') for line in h['call']]
        c.append(f'void sm3ds_hook_{addr:08x}(Ctx *ctx) {{ /* {h["asm"]} */')
        if DIAG:
            c.append(f'    sm3ds_hook_count[{n}]++; sm3ds_diag_tick();')
        c += [f'    {{ {b} }}' for b in body]
        c.append('}')
    (work / 'tramps.S').write_text('\n'.join(asm) + '\n')
    (work / 'hooks.c').write_text('\n'.join(c) + '\n')
    (work / 'payload.ld').write_text(LINKER.format(LOADER_ADDR=LOADER_ADDR, PAYLOAD_BASE=PAYLOAD_BASE, abs=''.join(f'{at(t)} = {t:#x};' + chr(10) for t in sorted(ABS))))

    clang = LLVM / 'clang.exe'
    objs = []
    for src, extra in [(ROOT / 'src' / 'mod_flight.cpp', CXXFLAGS), (ROOT / 'src' / 'mod_3ds' / 'support.c', []),
                       (work / 'hooks.c', []), (work / 'tramps.S', [])]:
        obj = work / (src.stem + '.o')
        run([clang] + CFLAGS + extra + [f'-DSM3DL_TEXT_SHIFT={shift}', '-c', src, '-o', obj])
        objs.append(obj)
    elf = work / 'payload.elf'
    run([LLVM / 'ld.lld.exe', '-T', work / 'payload.ld', '--gc-sections', '-o', elf] + objs)

    sections = run([LLVM / 'llvm-readelf.exe', '-S', '-W', elf])
    for bad in ('.init_array', '.ctors', '.preinit_array', '.got'):
        if bad in sections:
            raise SystemExit(f'payload has {bad}: global constructors or PIC code are not supported')
    syms = {}
    for line in run([LLVM / 'llvm-nm.exe', elf]).splitlines():
        parts = line.split()
        if len(parts) == 3:
            syms[parts[2]] = int(parts[0], 16)
    for name in ['__payload_start', '__bss_start', '__bss_end', 'sm3ds_loader', 'sm3ds_options']:
        if name not in syms:
            raise SystemExit(f'no {name} in the payload')
    if syms['sm3ds_loader'] != LOADER_ADDR:
        raise SystemExit('loader not at LOADER_ADDR')

    run([LLVM / 'llvm-objcopy.exe', '-O', 'binary', '-j', '.loader', elf, out / 'loader.bin'])
    run([LLVM / 'llvm-objcopy.exe', '-O', 'binary', '-j', '.text', '-j', '.rodata', '-j', '.data',
         elf, out / 'payload.bin'])
    payload = (out / 'payload.bin').read_bytes()
    pad = syms['__bss_start'] - PAYLOAD_BASE - len(payload)
    if 0 < pad < 8:  # ALIGN(8) before .bss
        payload += bytes(pad)
        (out / 'payload.bin').write_bytes(payload)
    loader = (out / 'loader.bin').read_bytes()
    if len(payload) != syms['__bss_start'] - PAYLOAD_BASE:
        raise SystemExit(f'payload.bin is {len(payload):#x} bytes, expected {syms["__bss_start"] - PAYLOAD_BASE:#x}')
    if LOADER_ADDR + len(loader) > 0x3a2000:
        raise SystemExit('loader does not fit in the text pages')
    info = {
        'payload_base': PAYLOAD_BASE, 'bss_start': syms['__bss_start'], 'bss_end': syms['__bss_end'],
        'loader_addr': LOADER_ADDR, 'entry': {'addr': ENTRY, 'raw': ENTRY_RAW},
        'options': syms['sm3ds_options'],  # u32, bit 0 P-meter sound (src/mod_3ds/support.c)
        'hooks': [{'addr': a, 'raw': h['raw'], 'asm': h['asm'], 'tramp': syms[f'tramp_{a:08x}']}
                  for a, h in hooks],
    }
    (out / 'payload.json').write_text(json.dumps(info, indent=1) + '\n')
    print(f'{region}: payload {len(payload)} bytes at {PAYLOAD_BASE:#x}, bss {syms["__bss_end"] - syms["__bss_start"]} bytes, '
          f'loader {len(loader)} bytes, {len(hooks)} hook sites')


def main():
    for region in mod_hooks.REGIONS:
        build(region)


if __name__ == '__main__':
    main()
