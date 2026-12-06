// Platform layer for the Tanooki flight mod (src/mod_flight.cpp), so the same
// source builds into the PC recomp and into the 3DS code patch
// (tools/build_3ds_payload.py defines SM3DL_3DS).
//
//   gptr(a)          host pointer to guest address a
//   mapped(a)        true if the page holding a can be read
//   now_s()          monotonic time in seconds
//   time_seed()      a varying 32-bit value (anim pick seed)
//   jump_held()      A or B is down
//   gcall(...)       call a game function (r0..r3, one stack word), every register left as it was
//   mod_getenv(n)    environment switch (PC only; the 3DS build uses the defaults)
//   mod_file_ok(rel) a file of the mod's RomFS is installed (3DS: always, LayeredFS)
//   MOD_LOG(...)     debug log line (PC only)
//   MOD_DATA         guest address of the mod's own data block (strings and scratch the game reads)
#pragma once

#include <stdint.h>

#ifdef SM3DL_3DS

#include "mod_3ds/ctx.h"

#define MOD_LOG_ON 0
#define MOD_LOG(...) ((void)0)

extern "C" {
double sm3ds_now_s();
uint32_t sm3ds_tick_lo();
int sm3ds_mapped(uint32_t addr);
void sm3ds_mapped_reset();
}

inline uint8_t *gptr(uint32_t a) { return reinterpret_cast<uint8_t *>(static_cast<uintptr_t>(a)); }
inline bool mapped(uint32_t a) { return sm3ds_mapped(a) != 0; }
inline double now_s() { return sm3ds_now_s(); }
inline uint32_t time_seed() { return sm3ds_tick_lo(); }
inline const char *mod_getenv(const char *) { return nullptr; }
inline bool mod_file_ok(const char *) { return true; }
// once per game frame (ground hook): forget the cached memory map
inline void frame_start() { sm3ds_mapped_reset(); }

// the game's isPadHoldJump(port) 0x26dc1c: A (mask 1) or B (mask 2) held on port 0
inline bool jump_held() { return reinterpret_cast<uint32_t (*)(uint32_t)>(0x26dc1cu)(0) != 0; }

// a direct call on 3DS: the handler already runs on the game's own stack
inline uint32_t gcall(Ctx *, uint32_t fn, uint32_t, uint32_t r0, uint32_t r1 = 0, uint32_t r2 = 0,
                      uint32_t r3 = 0, uint32_t stack0 = 0) {
    return reinterpret_cast<uint32_t (*)(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t)>(
        static_cast<uintptr_t>(fn))(r0, r1, r2, r3, stack0);
}

#define mod_memcpy __builtin_memcpy
#define mod_memcmp __builtin_memcmp
#define mod_memset __builtin_memset
inline float fabsv(float x) { return __builtin_fabsf(x); }
inline float sqrtv(float x) { return __builtin_sqrtf(x); }

extern "C" uint8_t sm3ds_mod_data[0x200];
#define MOD_DATA (static_cast<uint32_t>(reinterpret_cast<uintptr_t>(sm3ds_mod_data)))

#else // PC recomp

#include "frontend/frontend.h"
#include "memory.h"
#include "platform.h"
#include "recomp.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>

#define mod_memcpy std::memcpy
#define mod_memcmp std::memcmp
#define mod_memset std::memset
inline float fabsv(float x) { return std::fabs(x); }
inline float sqrtv(float x) { return std::sqrt(x); }

#define MOD_LOG_ON 1
#define MOD_LOG(...)                                                                               \
    do {                                                                                           \
        std::fprintf(stderr, "[flight] " __VA_ARGS__);                                             \
        std::fputc('\n', stderr);                                                                  \
    } while (0)

inline uint8_t *gptr(uint32_t a) { return recomp_mem + a; }
inline bool mapped(uint32_t a) { return mem::is_committed(a); }
inline double now_s() {
    return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
inline uint32_t time_seed() {
    return static_cast<uint32_t>(std::chrono::steady_clock::now().time_since_epoch().count());
}
inline const char *mod_getenv(const char *name) { return std::getenv(name); }
inline bool mod_file_ok(const char *rel) {
    std::error_code ec;
    auto f = platform::data_dir() / "mods" / "0004000000053f00" / "romfs" / rel;
    bool have = std::filesystem::exists(f, ec);
    if (!have) MOD_LOG("missing %s", f.string().c_str());
    return have;
}
inline void frame_start() {}

inline bool jump_held() { return (frontend::input().buttons & (frontend::BTN_A | frontend::BTN_B)) != 0; }

// fn(r0..r3, [sp] = stack0) as a guest call below the hooked function's stack
inline uint32_t gcall(Ctx *ctx, uint32_t fn, uint32_t ret, uint32_t r0, uint32_t r1 = 0, uint32_t r2 = 0,
                      uint32_t r3 = 0, uint32_t stack0 = 0) {
    Ctx saved = *ctx;
    uint32_t sp = (ctx->r[13] - 32) & ~7u;
    wr32(sp, stack0);
    ctx->r[0] = r0;
    ctx->r[1] = r1;
    ctx->r[2] = r2;
    ctx->r[3] = r3;
    ctx->r[13] = sp;
    ctx->r[14] = ret;
    recomp_call_indirect(ctx, fn);
    uint32_t result = ctx->r[0];
    *ctx = saved;
    return result;
}

// spare guest memory between the end of .bss (0x472058) and the page end
constexpr uint32_t MOD_DATA = 0x472e00;

#endif

// MOD_DATA layout (0x200 bytes)
#define MOD_HUD_ARCHIVE_NAME (MOD_DATA + 0x000) // "CounterPowerMeterRun\0"
#define MOD_HUD_TEXT (MOD_DATA + 0x040)         // UTF-16 meter text
#define MOD_AREA_SCRATCH (MOD_DATA + 0x100)     // clamped player position for area tests
#define MOD_FLIGHT_NAME (MOD_DATA + 0x180)      // "Flight" / "FlightB"
#define MOD_P_SOUND_NAME (MOD_DATA + 0x190)     // "SePmDashLoopStartBak2\0"
#define MOD_SAFESTRING (MOD_DATA + 0x1c0)       // sead::SafeString {vtable, chars} handed to calls
