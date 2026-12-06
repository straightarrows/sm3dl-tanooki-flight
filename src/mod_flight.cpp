// SMB3-style Tanooki flight.
//
// Dash on the ground to fill a P-meter. Jump while it is full and the flight
// window opens: for a few seconds every tap of the jump button gives Mario a
// short burst of lift, like the Raccoon leaf in Super Mario Bros. 3. Holding the
// button does nothing extra (the game's own tail float still works).
//
// Hooks (tools/prepare_recompiler.py):
//   0x1bb300 ground move controller, r4 = controller, [r4+20] = move kind
//            (0 walk, 1 run, 2 dash, 3 star dash, 4 dash start)
//   0x259134 / 0x259164 end of the shared air control 0x258cd8, r4 = air state
//            [state+4] = player holder, [holder+0] = actor, [actor+36] velocity,
//            [actor+108] gravity axis, [[holder+64]] = power-up
//            (3 Tanooki, 5 Statue Tanooki, 6 White Tanooki)
//   culling hooks, see "culling while flying" below
//
// The camera is entirely the game's own: the mod never touches it.
//
// Environment switches:
//   SM3DL_FLIGHT=0           turn the mod off
//   SM3DL_FLIGHT_LOG=1       print P-meter / flight events to the console
//   SM3DL_FLIGHT_ANY_FORM=1  allow flight in every power-up (testing)
//   SM3DL_FLIGHT_MAX_HEIGHT=N  no lift more than N units above the takeoff point
//                              (0 = no limit; the log prints the height reached)
#include "frontend/frontend.h"
#include "memory.h"
#include "platform.h"
#include "recomp.h"

#include <algorithm>
#include <chrono>
#include <initializer_list>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>

namespace {

using clock_type = std::chrono::steady_clock;

// tuning, in seconds unless noted
constexpr double PMETER_FILL = 2.0;     // continuous dashing needed to fill the meter
constexpr double LAND_GRACE = 0.3;      // after landing, the meter doesn't drain this long (landing move kinds)
constexpr double PMETER_DRAIN = 0.5;    // time for a full meter to empty when not dashing
constexpr double FLIGHT_TIME = 4.25;    // SMB3's flight window
constexpr double LIFT_TIME = 0.22;      // lift after each tap
constexpr double TAKEOFF_WINDOW = 0.15; // frames used to measure the jump speed
constexpr double JUMP_WINDOW = 0.1;     // after leaving the ground, time to see the jump go up
constexpr double AIR_RECENT = 0.08;     // air control ran this recently -> airborne
constexpr double AIR_HOLD = 0.5;        // ...or in the last frame, up to this long ago
constexpr float LIFT_FACTOR = 0.8f;     // lift speed relative to the takeoff jump speed
constexpr float LIFT_MIN = 0.8f, LIFT_FALLBACK = 2.0f;
// lift for a mid-air takeoff (after running off a ledge): no jump to measure,
// so the last measured lift is used, or this (a Tanooki run-jump gives ~28)
constexpr float LIFT_DEFAULT = 28.0f;
constexpr double LOST_PLAYER = 0.5;    // no player hook this long -> stop (level change)
// spare guest memory between the end of .bss (0x472058) and the page end,
// used for the clamped player position handed to area tests
constexpr uint32_t AREA_SCRATCH = 0x472f00;
constexpr float BIG_RADIUS = 2000.0f;        // actors this big are never culled in flight
constexpr float NO_CULL_RADIUS = 1.0e7f;     // passes every frustum and distance test
constexpr int KEEP_MAX = 256;                // SwitchKeepOnArea boxes remembered per flight
constexpr float AREA_STEP = 250.0f;          // height step of the area test sweep
constexpr float AREA_BELOW = 1000.0f;        // the sweep reaches this far below the takeoff height
constexpr float CLIP_SIDE = 1.1f;            // in-flight clip override: horizontal frustum widening
// CLIP_UP / FAR_PER_CLIMB / FAR_MAX_SCALE / CLIMB_MARGIN are in Config (env-tunable).
// Build 14 used 2.2 / 2.0 / 4.0 / unlimited: once the climb stopped resetting
// mid-flight that drew far too much for the whole flight and slowed it down.

constexpr uint32_t JUMP_BUTTONS = frontend::BTN_A | frontend::BTN_B;

struct Vec3 {
    float x, y, z;
};

bool env_flag(const char *name, bool fallback) {
    const char *v = std::getenv(name);
    if (!v || !*v) return fallback;
    return !(v[0] == '0' || v[0] == 'n' || v[0] == 'N' || v[0] == 'f' || v[0] == 'F');
}

float env_float(const char *name, float fallback) {
    const char *v = std::getenv(name);
    if (!v || !*v) return fallback;
    return std::strtof(v, nullptr);
}

struct Config {
    bool enabled = env_flag("SM3DL_FLIGHT", true);
    bool log = env_flag("SM3DL_FLIGHT_LOG", false);
    bool any_form = env_flag("SM3DL_FLIGHT_ANY_FORM", false);
    float max_height = env_float("SM3DL_FLIGHT_MAX_HEIGHT", 0.0f);
    // in-flight culling: vertical frustum widening (1-1's high coins need ~2)
    float clip_up = env_float("SM3DL_FLIGHT_CLIP_UP", 2.0f);
    // in-flight draw distance: far + far_per_climb * climb, at most far_max times far
    float far_per_climb = env_float("SM3DL_FLIGHT_FAR_PER_CLIMB", 1.0f);
    float far_max = env_float("SM3DL_FLIGHT_FAR_MAX", 2.0f);
    // vertical clip margin added for the climb, at most this much
    float climb_margin = env_float("SM3DL_FLIGHT_CLIMB_MARGIN", 500.0f);
    // testing: keep this item in the reserve slot (3 = Super Leaf); 0 = off
    int test_stock = int(env_float("SM3DL_TEST_STOCK", 0.0f));
    // testing: star coins added to the save slot once (see sm3dl_test_star_coins)
    int test_star_coins = int(env_float("SM3DL_TEST_STAR_COINS", 0.0f));
};

const Config &config() {
    static Config c;
    return c;
}

#define FLOG(...)                                                                                  \
    do {                                                                                           \
        if (config().log) {                                                                        \
            std::fprintf(stderr, "[flight] " __VA_ARGS__);                                         \
            std::fputc('\n', stderr);                                                              \
        }                                                                                          \
    } while (0)

// debug log only: once a second, game frames run (ground hook calls; the
// game logic runs at 30 Hz) and the time spent inside this file's hooks
struct Perf {
    clock_type::time_point start{};
    uint32_t frames = 0;
    double hook_s = 0.0;
    uint64_t hook_calls = 0;
} perf;

struct HookTimer {
    clock_type::time_point t0;
    bool on;
    HookTimer() : on(config().log) {
        if (on) t0 = clock_type::now();
    }
    ~HookTimer() {
        if (on) {
            perf.hook_s += std::chrono::duration<double>(clock_type::now() - t0).count();
            ++perf.hook_calls;
        }
    }
};
#define HOOK_TIMER HookTimer hook_timer_

struct State {
    clock_type::time_point last_ground{}, last_air{}, flight_end{}, lift_end{}, takeoff_start{};
    bool seen_ground = false, seen_air = false;
    double pmeter = 0.0; // 0..1
    bool flying = false;
    bool measuring = false;
    float lift_speed = LIFT_FALLBACK;
    uint32_t prev_buttons = 0;
    int last_mode = -1;
    // shared with the culling hooks
    uint32_t actor = 0;
    Vec3 up{0.0f, 1.0f, 0.0f};
    float takeoff_height = 0.0f, max_height_seen = 0.0f, climb = 0.0f;
    bool aloft = false;    // from a flight takeoff until Mario is back on the ground
    bool aggressive = false; // this flight plays "FlightB" (lean + propeller tail) instead of "Flight"
    uint32_t rng = 0;        // xorshift state for the per-flight anim pick
    uint32_t air_frames = 0;
    // frame-based airborne test: a long frame (PC hitch, 3DS slowdown) must not
    // look like a new jump, or a mid-air "takeoff" resets the climb and the culling
    uint32_t ground_calls = 0, air_mark = 0;
    bool was_air = false;                 // the last ground hook call was airborne
    clock_type::time_point landed_at{};
    clock_type::time_point jump_window_end{}; // takeoff allowed until (see JUMP_WINDOW)
    float last_lift = LIFT_DEFAULT;           // last measured lift, for mid-air takeoffs
    // SwitchKeepOnArea boxes that held the player this flight (kept on until landing)
    uint32_t keep[KEEP_MAX] = {};
    int keep_count = 0;
    bool keep_player = false; // the current KeepOn update is testing the player
    uint32_t clip_view = 0;   // view holder of the clip test in progress (debug log)
    bool clip_far_game = true; // the game's own far-test flag (r2) for the clip test in progress
    bool far_logged = false;
    uint32_t off_logged[KEEP_MAX] = {}; // debug: KeepOn boxes already logged as off
    int off_count = 0;
    uint32_t clip_forced = 0;           // debug: clip tests overridden since the last status line
    uint32_t clip_far_count = 0;        // debug: actors hidden by the in-flight draw distance
} g;

double seconds(clock_type::duration d) { return std::chrono::duration<double>(d).count(); }

// True while Mario is airborne: the air control ran very recently, or during the
// last ground-hook frame (a frame counter, so a slow frame is not a landing).
bool air_recent(clock_type::time_point last, uint32_t mark, clock_type::time_point now) {
    double age = seconds(now - last);
    if (age < AIR_RECENT) return true;
    return age < AIR_HOLD && g.ground_calls - mark <= 1;
}

bool readable(uint32_t addr, uint32_t size) {
    return addr >= 0x1000 && mem::is_committed(addr) && mem::is_committed(addr + size - 1);
}

Vec3 read_vec(uint32_t a) {
    Vec3 v;
    std::memcpy(&v, recomp_mem + a, sizeof v);
    return v;
}

void write_vec(uint32_t a, const Vec3 &v) { std::memcpy(recomp_mem + a, &v, sizeof v); }

float dot(const Vec3 &a, const Vec3 &b) { return a.x * b.x + a.y * b.y + a.z * b.z; }

float rd_f32(uint32_t a) {
    float v;
    std::memcpy(&v, recomp_mem + a, sizeof v);
    return v;
}

// power-up of the player that owns this air state, or -1
int power_up(uint32_t holder) {
    if (!readable(holder + 64, 4)) return -1;
    uint32_t p = rd32(holder + 64);
    if (!readable(p, 4)) return -1;
    uint32_t mode = rd32(p);
    return mode <= 16 ? int(mode) : -1;
}

bool is_tanooki(int mode) { return mode == 3 || mode == 5 || mode == 6; }

// The game's own player lookup (0x250a7c -> 0x189160 -> 0x28e688):
// scene = [0x3e23c4], player = [scene+92], position = [player+20] + 4.
uint32_t game_player() {
    if (!readable(0x3e23c4, 4)) return 0;
    uint32_t scene = rd32(0x3e23c4);
    if (!readable(scene + 92, 4)) return 0;
    uint32_t player = rd32(scene + 92);
    return readable(player + 20, 4) ? player : 0;
}

bool game_player_pos(Vec3 &out) {
    uint32_t player = game_player();
    if (!player) return false;
    uint32_t pose = rd32(player + 20);
    if (!readable(pose + 4, 12)) return false;
    std::memcpy(&out, recomp_mem + pose + 4, sizeof out);
    return true;
}

// follows a chain of pointer loads; 0 if any link is unreadable
uint32_t chain(uint32_t a, std::initializer_list<uint32_t> offs) {
    for (uint32_t o : offs) {
        if (!a || !readable(a + o, 4)) return 0;
        a = rd32(a + o);
    }
    return a;
}

// "is Tanooki" 0x2cf184 reads [[[[x+40]+116]+64]]; try it from the player
// actor, then the older guess through the air state's holder
int power_up_any(uint32_t holder) {
    uint32_t player = game_player();
    if (player) {
        uint32_t p = chain(player, {40, 116, 64});
        if (p && readable(p, 4) && rd32(p) <= 16) return int(rd32(p));
        p = chain(player, {116, 64});
        if (p && readable(p, 4) && rd32(p) <= 16) return int(rd32(p));
    }
    return power_up(holder);
}

} // namespace

// P sound (tools/build_p_sound.py puts the looping P buzz into the unused
// SePmDashLoopStartBak2 slot of RedPepperSound.bcsar). It plays while the
// P-meter is full and through the flight window:
// al::startSe(iface, SafeString) 0x27109c when it starts, al::stopSe(iface,
// SafeString, fade) 0x273b1c when it ends. iface = form actor + 8 (see
// audio_iface), whose getter [vtbl+8] is "ldr r0,[r0,#48]; bx lr" (the
// AudioKeeper at actor + 0x38); the game does not check the keeper for null, so we do.
// On 3DS: the same two calls from the existing ground and air hooks.
namespace {
constexpr uint32_t P_SOUND_NAME = 0x472f90;  // "SePmDashLoopStartBak2\0", 22 bytes, spare page
constexpr uint32_t START_SE = 0x27109c;
constexpr uint32_t STOP_SE = 0x273b1c;
constexpr uint32_t P_SOUND_FADE = 6;         // frames
constexpr uint32_t SAFESTRING_VTBL_SE = 0x3d9c3c;
const char P_SOUND[] = "SePmDashLoopStartBak2";

bool p_sound_on = false;
uint32_t p_sound_iface = 0;

bool p_sound_ok() {
    static const bool ok = [] {
        if (!env_flag("SM3DL_P_SOUND", true)) return false;
        std::error_code ec;
        auto f = platform::data_dir() / "mods" / "0004000000053f00" / "romfs" / "SoundData" /
                 "RedPepperSound.bcsar";
        bool have = std::filesystem::exists(f, ec);
        if (!have) FLOG("no P sound (%s missing)", f.string().c_str());
        return have;
    }();
    return ok;
}

// actor + 8 if it is a LiveActor audio interface with a keeper, else 0
uint32_t actor_iface(uint32_t actor) {
    if (!actor || !readable(actor + 8, 4) || !readable(actor + 0x38, 4)) return 0;
    uint32_t vt = rd32(actor + 8);
    if (!readable(vt + 8, 4)) return 0;
    uint32_t getter = rd32(vt + 8);
    if (!readable(getter, 8) || rd32(getter) != 0xe5900030u || rd32(getter + 4) != 0xe12fff1eu) return 0;
    uint32_t keeper = rd32(actor + 0x38);
    if (!keeper || !readable(keeper, 16)) return 0;
    return actor + 8;
}

// Mario's sounds play on the model actor of his current form, not on the
// PlayerActor (whose keeper is null): holder = [player+164], form actor =
// [holder + 16 + 4*[holder+44]], as 0x132c98 / 0x273b00 do.
uint32_t audio_iface(uint32_t player) {
    if (!player || !readable(player + 164, 4)) return 0;
    uint32_t holder = rd32(player + 164);
    if (!readable(holder + 16, 32)) return 0;
    uint32_t idx = rd32(holder + 44);
    if (idx >= 8 || !readable(holder + 16 + 4 * idx, 4)) return 0;
    uint32_t form = rd32(holder + 16 + 4 * idx);
    if (uint32_t i = actor_iface(form)) return i;
    return actor_iface(player);
}

void call_se(Ctx *ctx, uint32_t fn, uint32_t iface, uint32_t ret, uint32_t fade) {
    if (!readable(P_SOUND_NAME, sizeof P_SOUND)) return;
    if (std::memcmp(recomp_mem + P_SOUND_NAME, P_SOUND, sizeof P_SOUND) != 0)
        std::memcpy(recomp_mem + P_SOUND_NAME, P_SOUND, sizeof P_SOUND);
    Ctx saved = *ctx;
    uint32_t sp = (ctx->r[13] - 16) & ~7u;
    wr32(sp, SAFESTRING_VTBL_SE);
    wr32(sp + 4, P_SOUND_NAME);
    ctx->r[0] = iface;
    ctx->r[1] = sp;
    ctx->r[2] = fade;
    ctx->r[13] = sp;
    ctx->r[14] = ret;
    recomp_call_indirect(ctx, fn);
    *ctx = saved;
}
} // namespace

// from the ground and air hooks, once per frame
void p_sound_update(Ctx *ctx, uint32_t ret) {
    if (!p_sound_ok()) return;
    uint32_t player = game_player();
    uint32_t iface = audio_iface(player);
    static uint32_t p_sound_player = 0;
    if (p_sound_on && iface != p_sound_iface) {
        // same player, new form: its old model actor still exists, so stop the
        // sound there. New scene or player: the old keeper is gone with its sound.
        if (player == p_sound_player && actor_iface(p_sound_iface - 8) == p_sound_iface)
            call_se(ctx, STOP_SE, p_sound_iface, ret, P_SOUND_FADE);
        p_sound_on = false;
        FLOG("P sound: form or player changed");
    }
    static bool logged_none = false;
    if (!iface && !logged_none && player && g.pmeter >= 1.0) {
        logged_none = true;
        FLOG("P sound: no audio interface for player %08x", player);
    }
    bool want = config().enabled && iface &&
                (g.pmeter >= 1.0 || (g.flying && clock_type::now() < g.flight_end));
    if (want == p_sound_on) return;
    if (want) {
        call_se(ctx, START_SE, iface, ret, 0);
        p_sound_iface = iface;
        p_sound_player = player;
        FLOG("P sound: start (iface %08x)", iface);
    } else {
        call_se(ctx, STOP_SE, iface, ret, P_SOUND_FADE);
        FLOG("P sound: stop");
    }
    p_sound_on = want;
}

// P-meter HUD (tools/build_p_meter_hud.py): a copy of the CounterTimeLimitMini
// layout named CounterPowerMeterRun, moved left, its backing picture hidden and
// its text boxes widened, plus four glyphs added to PictureFont20:
// U+E000 / U+E001 arrow off / on, U+E002 P-wing off, 'p' (the game's own) P-wing on.
// Made like the game makes CounterTimeLimitMini (0x194a68), from the end of
// PlayerActor init 0x131abc (ActorInitInfo at [sp+180], LayoutInitInfo = [info+4]):
//   mem = allocFromCurrentHeap(48) 0x2932b0
//   makeLayout(mem, sjis name 0x194ab8, "CounterPowerMeterRun", lytinfo, 0) 0x27569c
//   vtables 0x3ced30 / 0x3ced60 / 0x3ced74 at +0 / +4 / +8, then kill (vtbl[2])
// Per frame: appear (vtbl[1], plays "Appear") / kill, and when the text changes
// setPaneString(actor, SafeString "TxtTime", text, 0) 0x27bf34, as 0x1dea7c does.
// On 3DS: one extra branch at 0x132688 and the per-frame calls from the
// existing ground and air hooks; the strings live in the spare page after .bss.
namespace {
constexpr uint32_t HUD_ARCHIVE_NAME = 0x472e00; // "CounterPowerMeterRun\0"
constexpr uint32_t HUD_TEXT = 0x472e40;         // UTF-16 meter text
constexpr uint32_t HUD_SJIS_NAME = 0x194ab8;    // CounterTimeLimitMini's display name
constexpr uint32_t ALLOC_CURRENT_HEAP = 0x2932b0;
constexpr uint32_t MAKE_LAYOUT = 0x27569c;
constexpr uint32_t SET_PANE_STRING = 0x27bf34;
constexpr uint32_t PANE_NAME = 0x2578ac;        // "TxtTime"
constexpr uint32_t COUNTER_VTBL[3] = {0x3ced30, 0x3ced60, 0x3ced74};
constexpr uint32_t COUNTER_SIZE = 48;
const char HUD_LAYOUT[] = "CounterPowerMeterRun";
constexpr int HUD_ARROWS = 6;
constexpr double HUD_HIDE_DELAY = 1.0; // empty this long -> hide
constexpr double HUD_FLASH = 0.0625;   // P flash half-period (8 Hz)

struct HudEntry {
    uint32_t player = 0, counter = 0;
};
HudEntry hud[4];
int hud_next = 0;
bool hud_shown = false;
uint32_t hud_counter = 0; // counter the state below belongs to
char16_t hud_text[HUD_ARROWS + 2] = {};
clock_type::time_point hud_last_lit{};

bool p_meter_hud_ok() {
    static const bool ok = [] {
        if (!env_flag("SM3DL_P_METER", true)) return false;
        std::error_code ec;
        auto romfs = platform::data_dir() / "mods" / "0004000000053f00" / "romfs";
        for (auto f : {romfs / "LayoutData" / "CounterPowerMeterRun.szs",
                       romfs / "LocalizedData" / "EuEnglish" / "LayoutData" / "Font.szs"}) {
            if (!std::filesystem::exists(f, ec)) {
                FLOG("no P-meter HUD (%s missing)", f.string().c_str());
                return false;
            }
        }
        return true;
    }();
    return ok;
}

// fn(r0..r3, [sp] = stack0) as a guest call that leaves every register as it was
uint32_t guest_call(Ctx *ctx, uint32_t fn, uint32_t ret, uint32_t r0, uint32_t r1 = 0, uint32_t r2 = 0,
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

void counter_method(Ctx *ctx, uint32_t counter, int slot, uint32_t ret) {
    uint32_t vt = rd32(counter);
    if (vt != COUNTER_VTBL[0]) return;
    guest_call(ctx, rd32(vt + 4 * slot), ret, counter);
}

void set_text(Ctx *ctx, uint32_t counter, uint32_t ret) {
    std::memcpy(recomp_mem + HUD_TEXT, hud_text, sizeof hud_text);
    Ctx saved = *ctx;
    uint32_t sp = (ctx->r[13] - 32) & ~7u;
    wr32(sp + 16, SAFESTRING_VTBL_SE); // SafeString{"TxtTime"} in our frame, above the callee's
    wr32(sp + 20, PANE_NAME);
    ctx->r[0] = counter;
    ctx->r[1] = sp + 16;
    ctx->r[2] = HUD_TEXT;
    ctx->r[3] = 0;
    ctx->r[13] = sp;
    ctx->r[14] = ret;
    recomp_call_indirect(ctx, SET_PANE_STRING);
    *ctx = saved;
}

uint32_t hud_for(uint32_t player) {
    if (!player) return 0;
    for (auto &e : hud)
        if (e.player == player) return e.counter;
    return 0;
}
} // namespace

// end of PlayerActor init (0x132688, add sp, sp, #168): r4 = the player
extern "C" void sm3dl_hud_player_init(Ctx *ctx, uint32_t ret) {
    uint32_t player = ctx->r[4];
    for (auto &e : hud)
        if (e.player == player) e = {};
    if (!config().enabled || !p_meter_hud_ok()) return;
    uint32_t sp = ctx->r[13];
    if (!readable(sp + 180, 4)) return;
    uint32_t info = rd32(sp + 180);
    if (!readable(info + 4, 4)) return;
    uint32_t lytinfo = rd32(info + 4);
    if (!lytinfo || !readable(lytinfo, 4) || !readable(HUD_ARCHIVE_NAME, 0x60)) return;
    std::memcpy(recomp_mem + HUD_ARCHIVE_NAME, HUD_LAYOUT, sizeof HUD_LAYOUT);

    uint32_t mem = guest_call(ctx, ALLOC_CURRENT_HEAP, ret, COUNTER_SIZE);
    if (!mem || !readable(mem, COUNTER_SIZE)) {
        FLOG("P-meter HUD: no memory");
        return;
    }
    uint32_t counter = guest_call(ctx, MAKE_LAYOUT, ret, mem, HUD_SJIS_NAME, HUD_ARCHIVE_NAME, lytinfo, 0);
    if (!counter || !readable(counter, COUNTER_SIZE)) return;
    for (int i = 0; i < 3; i++) wr32(counter + 4 * i, COUNTER_VTBL[i]);
    counter_method(ctx, counter, 2, ret); // kill: hidden until the meter moves
    hud[hud_next] = {player, counter};
    hud_next = (hud_next + 1) % 4;
    FLOG("P-meter HUD: counter %08x for player %08x", counter, player);
}

// from the ground and air hooks, once per frame
void p_meter_hud_update(Ctx *ctx, uint32_t ret) {
    if (!p_meter_hud_ok()) return;
    uint32_t counter = hud_for(game_player());
    if (counter != hud_counter) { // new scene: the counter starts hidden
        hud_counter = counter;
        hud_shown = false;
        std::memset(hud_text, 0, sizeof hud_text);
    }
    if (!counter || !readable(counter, COUNTER_SIZE) || rd32(counter) != COUNTER_VTBL[0]) return;

    auto now = clock_type::now();
    bool window = g.flying && now < g.flight_end;
    int lit;
    bool p_on;
    if (window) { // the arrows run down with the flight time left
        double left = seconds(g.flight_end - now) / FLIGHT_TIME;
        lit = std::clamp(int(std::ceil(left * HUD_ARROWS)), 0, HUD_ARROWS);
        p_on = true;
    } else if (g.flying) {
        lit = 0;
        p_on = false;
    } else {
        lit = std::clamp(int(g.pmeter * HUD_ARROWS), 0, HUD_ARROWS);
        p_on = g.pmeter >= 1.0;
    }
    if (p_on) {
        double t = seconds(now.time_since_epoch());
        p_on = int(t / HUD_FLASH) % 2 == 0;
    }
    bool active = config().enabled && (lit > 0 || window || g.pmeter > 0.0);
    if (active) hud_last_lit = now;
    bool want = active || (hud_shown && seconds(now - hud_last_lit) < HUD_HIDE_DELAY);

    if (want != hud_shown) {
        counter_method(ctx, counter, want ? 1 : 2, ret);
        hud_shown = want;
        std::memset(hud_text, 0, sizeof hud_text); // the text is set again after appearing
        FLOG("P-meter HUD: %s", want ? "appear" : "hide");
    }
    if (!want) return;
    char16_t text[HUD_ARROWS + 2] = {};
    for (int i = 0; i < HUD_ARROWS; i++) text[i] = i < lit ? u'' : u'';
    text[HUD_ARROWS] = p_on ? u'p' : u'';
    if (std::memcmp(text, hud_text, sizeof text) == 0) return;
    std::memcpy(hud_text, text, sizeof text);
    set_text(ctx, counter, ret);
}

// star state S = [form holder+84] (changeToStar 0x2cf824 reaches it as
// [[[x+40]+116]+84]); the form holder is found the same way as power_up_any:
// [[player+40]+116] if that holds a valid form, else [player+116]
uint32_t star_state() {
    uint32_t player = game_player();
    if (!player) return 0;
    uint32_t holder = chain(player, {40, 116});
    if (!(holder && readable(holder + 64, 4) && readable(rd32(holder + 64), 4) && rd32(rd32(holder + 64)) <= 16))
        holder = chain(player, {116});
    return holder ? chain(holder, {84}) : 0;
}

bool star_active() {
    uint32_t star = star_state();
    return star && readable(star + 25, 1) && rd8(star + 25) != 0;
}

// once per frame from the ground move controller
extern "C" void sm3dl_flight_ground(Ctx *ctx, uint32_t ret) {
    HOOK_TIMER;
    if (config().log) {
        auto t = clock_type::now();
        if (perf.start == clock_type::time_point{}) perf.start = t;
        ++perf.frames;
        static clock_type::time_point last_frame{};
        if (last_frame != clock_type::time_point{}) {
            double gap = seconds(t - last_frame);
            if (gap >= 0.1 && gap < 5.0) // a hitch (longer = pause / loading screen)
                FLOG("stall: %.0f ms between game frames, %s", gap * 1000.0, g.aloft ? "aloft" : "not aloft");
        }
        last_frame = t;
        double span = seconds(t - perf.start);
        if (span >= 1.0) {
            FLOG("perf: %.1f game frames/s (30 = full speed), hooks %.2f ms/s in %llu calls, %s, %.0f above takeoff",
                 perf.frames / span, perf.hook_s * 1000.0 / span, (unsigned long long)perf.hook_calls,
                 g.aloft ? "aloft" : "not aloft", g.climb);
            perf = {};
            perf.start = t;
        }
    }
    uint32_t controller = ctx->r[4];
    if (!config().enabled || !readable(controller + 20, 4)) return;
    auto now = clock_type::now();
    double dt = g.seen_ground ? seconds(now - g.last_ground) : 0.0;
    if (dt > 0.1) dt = 0.1; // pause, loading, menus
    g.last_ground = now;
    ++g.ground_calls;
    if (!g.seen_ground) FLOG("ground hook running");
    g.seen_ground = true;

    bool airborne = g.seen_air && air_recent(g.last_air, g.air_mark, now);
    if (airborne) { // the meter holds while in the air
        g.was_air = true;
        return;
    }
    if (g.was_air) {
        g.was_air = false;
        g.landed_at = now;
    }

    if (g.aloft) {
        g.aloft = false;
        FLOG("landed, highest point %.1f above takeoff", g.max_height_seen);
    }
    if (g.flying) {
        // as in SMB3, landing keeps what is left of the meter: the flight time
        // not used up. Running tops it up again for the next takeoff.
        g.flying = false;
        g.pmeter = now < g.flight_end ? std::clamp(seconds(g.flight_end - now) / FLIGHT_TIME, 0.0, 1.0) : 0.0;
        FLOG("landed, flight over, P-meter %.2f left", g.pmeter);
    }

    uint32_t kind = rd32(controller + 20);
    static uint32_t last_kind = 0xffffffffu;
    if (kind != last_kind) {
        FLOG("move kind %u (P-meter %.2f)", kind, g.pmeter);
        last_kind = kind;
    }
    // kinds: 0 Walk, 1 Run, 2 Dash, 3 DashSuperStar (running with a star), 4 DashStart
    bool dashing = kind == 2 || kind == 3 || kind == 4;
    double before = g.pmeter;
    // only Tanooki forms (or any form with a star) build P: otherwise the meter
    // empties, which also hides the HUD and stops the P sound
    if (!config().any_form && !is_tanooki(power_up_any(0)) && !star_active())
        g.pmeter = 0.0;
    else if (dashing)
        g.pmeter += dt / PMETER_FILL;
    else if (seconds(now - g.landed_at) >= LAND_GRACE)
        g.pmeter -= dt / PMETER_DRAIN;
    if (g.pmeter > 1.0) g.pmeter = 1.0;
    if (g.pmeter < 0.0) g.pmeter = 0.0;
    if (before < 1.0 && g.pmeter >= 1.0) FLOG("P-meter full");
    if (before >= 1.0 && g.pmeter < 1.0) FLOG("P-meter lost");
    p_sound_update(ctx, ret);
    p_meter_hud_update(ctx, ret);
}

// end of the shared air control, once per frame while airborne
extern "C" void sm3dl_flight_air(uint32_t state) {
    HOOK_TIMER;
    if (!config().enabled || !readable(state + 4, 4)) return;
    uint32_t holder = rd32(state + 4);
    if (!readable(holder, 4)) return;
    uint32_t actor = rd32(holder);
    if (!readable(actor + 24, 24) || !readable(actor + 108, 12)) return;

    auto now = clock_type::now();
    bool was_airborne = g.seen_air && air_recent(g.last_air, g.air_mark, now);
    g.last_air = now;
    g.air_mark = g.ground_calls;
    ++g.air_frames;
    if (!g.seen_air) FLOG("air hook running");
    g.seen_air = true;

    uint32_t buttons = frontend::input().buttons;
    bool tapped = (buttons & JUMP_BUTTONS) && !(g.prev_buttons & JUMP_BUTTONS);
    g.prev_buttons = buttons;

    int mode = power_up_any(holder);
    if (mode != g.last_mode) {
        FLOG("power-up %d", mode);
        g.last_mode = mode;
    }
    bool can_fly = config().any_form || is_tanooki(mode);

    // up = opposite of gravity; the axis at +108 is normalised, pick the sign that
    // points away from the ground in a normal level (world -Y gravity)
    Vec3 axis = read_vec(actor + 108);
    float len = std::sqrt(dot(axis, axis));
    if (len < 0.5f) return;
    Vec3 up{axis.x / len, axis.y / len, axis.z / len};
    if (up.y < 0.0f) up = {-up.x, -up.y, -up.z};

    Vec3 vel = read_vec(actor + 36);
    float vup = dot(vel, up);
    Vec3 ppos;
    if (!game_player_pos(ppos)) ppos = read_vec(actor + 24);
    float height = dot(ppos, up);
    g.actor = actor;
    g.up = up;

    // Only a real jump takes off: the jump button is down when Mario leaves the
    // ground and he is moving up within JUMP_WINDOW. Running off a ledge (no
    // button, falling) keeps the meter and plays the normal fall; see air_tap.
    if (!was_airborne) {
        g.jump_window_end = (buttons & JUMP_BUTTONS)
            ? now + std::chrono::duration_cast<clock_type::duration>(std::chrono::duration<double>(JUMP_WINDOW))
            : now;
        FLOG("jump: P-meter %.2f, power-up %d, can fly %d, button %d, vup %.2f",
             g.pmeter, mode, int(can_fly), int((buttons & JUMP_BUTTONS) != 0), vup);
    }
    bool jumped = now < g.jump_window_end && (buttons & JUMP_BUTTONS) && vup > 0.0f;
    // Running off a ledge with a full meter is a normal fall; the first jump tap
    // in the air then takes off, with the remembered lift (nothing to measure).
    bool air_tap = tapped && !jumped && was_airborne && now >= g.jump_window_end;
    if ((jumped || air_tap) && !g.flying) {
        g.jump_window_end = now; // one takeoff check per jump
        // takeoff
        if (g.pmeter >= 1.0 && can_fly) {
            g.flying = true;
            g.flight_end = now + std::chrono::duration_cast<clock_type::duration>(
                                     std::chrono::duration<double>(FLIGHT_TIME));
            g.takeoff_start = now;
            if (jumped) {
                g.measuring = true;
                g.lift_speed = 0.0f;
            } else {
                g.measuring = false;
                g.lift_speed = g.last_lift; // the tap below lifts at once
            }
            // a re-takeoff before landing keeps the first takeoff's height and
            // latched boxes, so the culling stays relaxed for the whole climb
            if (!g.aloft) {
                g.takeoff_height = height;
                g.max_height_seen = 0.0f;
                g.keep_count = 0;
                g.off_count = 0;
            }
            g.aloft = true;
            g.far_logged = false;
            g.clip_forced = 0;
            // 1 flight in 4 gets the aggressive anim (a few integer ops: fine on 3DS)
            if (!g.rng) g.rng = uint32_t(now.time_since_epoch().count()) | 1u;
            g.rng ^= g.rng << 13; g.rng ^= g.rng >> 17; g.rng ^= g.rng << 5;
            g.aggressive = (g.rng >> 8) % 4 == 0;
            FLOG("takeoff%s (power-up %d, axis %.2f %.2f %.2f, %s anim)", jumped ? "" : " mid-air",
                 mode, axis.x, axis.y, axis.z, g.aggressive ? "aggressive" : "traditional");
            static bool probed = false;
            if (!probed && config().log) {
                probed = true;
                uint32_t pl = game_player();
                auto v = [](uint32_t a) { return a && readable(a, 4) ? rd32(a) : 0xdeadu; };
                FLOG("probe: player %08x actor %08x holder %08x pos %.1f %.1f %.1f",
                     pl, actor, holder, ppos.x, ppos.y, ppos.z);
                FLOG("probe: [P+40,116,64] -> %08x val %u | [P+116,64] -> %08x val %u | [H+64] -> %08x val %u",
                     chain(pl, {40, 116, 64}), v(chain(pl, {40, 116, 64})),
                     chain(pl, {116, 64}), v(chain(pl, {116, 64})),
                     chain(holder, {64}), v(chain(holder, {64})));
            }
        }
    }

    if (g.aloft && height - g.takeoff_height > g.max_height_seen)
        g.max_height_seen = height - g.takeoff_height;
    g.climb = g.aloft ? std::max(0.0f, height - g.takeoff_height) : 0.0f;
    if (config().log && g.aloft && g.air_frames % 30 == 0) {
        Vec3 eye{};
        uint32_t view = readable(g.clip_view, 4) ? rd32(g.clip_view) : 0;
        if (view && readable(view + 36, 12)) eye = read_vec(view + 36);
        FLOG("aloft: %.0f above takeoff, Mario %.0f %.0f %.0f, eye %.0f %.0f %.0f, %d boxes kept, %u clip tests overridden, %u past draw distance",
             g.climb, ppos.x, ppos.y, ppos.z, eye.x, eye.y, eye.z, g.keep_count, g.clip_forced, g.clip_far_count);
        g.clip_forced = 0;
        g.clip_far_count = 0;
    }

    if (!g.flying) return;
    if (!can_fly || now >= g.flight_end) {
        g.flying = false;
        g.pmeter = 0.0;
        FLOG("flight time over");
        return;
    }

    if (g.measuring) {
        if (vup > g.lift_speed) g.lift_speed = vup;
        if (seconds(now - g.takeoff_start) >= TAKEOFF_WINDOW) {
            g.measuring = false;
            float s = g.lift_speed * LIFT_FACTOR;
            g.lift_speed = s >= LIFT_MIN ? s : LIFT_FALLBACK;
            if (s >= LIFT_MIN) g.last_lift = s;
            FLOG("lift speed %.3f", g.lift_speed);
        }
    }

    if (tapped) FLOG("tap: lift");
    if (tapped) g.lift_end = now + std::chrono::duration_cast<clock_type::duration>(
                                       std::chrono::duration<double>(LIFT_TIME));

    bool too_high = config().max_height > 0.0f &&
                    height - g.takeoff_height >= config().max_height;
    if (now < g.lift_end && !too_high) {
        float target = g.measuring ? (g.lift_speed > LIFT_MIN ? g.lift_speed : LIFT_FALLBACK)
                                   : g.lift_speed;
        if (vup < target) {
            float add = target - vup;
            vel.x += up.x * add;
            vel.y += up.y * add;
            vel.z += up.z * add;
            write_vec(actor + 36, vel);
        }
    }
}

// ---- culling while flying -------------------------------------------------
// The game decides what to show from where Mario stands: thin floor-level
// boxes (ViewCtrlArea, SwitchKeepOnArea) switch scenery, coins and the far
// water on and off, and each actor has a draw distance. Flying high breaks
// those assumptions, so while Mario is aloft after a flight takeoff:
//   - areas he has been in stay on until he lands (nothing switches off),
//   - area tests alternate between his real position and the same spot at
//     the takeoff height, so floor boxes below him are still found,
//   - the per-actor draw distance is off (only the view frustum culls).
// Each one only changes a value the game already uses, so it maps onto a
// small 3DS code patch.

// true while Mario is up after a flight takeoff; a level change or death
// (no player hook for LOST_PLAYER) ends it even without a landing
static bool aloft_now() {
    if (!g.aloft) return false;
    auto now = clock_type::now();
    if (seconds(now - g.last_air) > LOST_PLAYER && seconds(now - g.last_ground) > LOST_PLAYER) {
        g.aloft = false;
        g.climb = 0.0f;
        return false;
    }
    return true;
}

// The player position, or a copy of it: the stage-wide SwitchKeepOnArea update
// (caller 0x18b540) gets a stack copy from 0x27a5cc, not the actor's own field.
static bool is_player_pos(uint32_t pos) {
    uint32_t player = game_player();
    if (!player || !readable(player + 20, 4)) return false;
    uint32_t own = rd32(player + 20) + 4;
    if (pos == own) return true;
    if (!readable(pos, 12) || !readable(own, 12)) return false;
    Vec3 a = read_vec(pos), b = read_vec(own);
    return std::fabs(a.x - b.x) < 1.0f && std::fabs(a.y - b.y) < 1.0f && std::fabs(a.z - b.z) < 1.0f;
}

// ViewCtrl update 0x1c2ae0, at `cmp r0, #1` (entry count) before it clears every
// ViewId entry's on-flag. Returning 0 skips the clear, so areas found this
// frame are added to those already on (latched from takeoff until landing).
extern "C" uint32_t sm3dl_flight_view_keep(uint32_t count) {
    HOOK_TIMER;
    return aloft_now() ? 0u : count;
}

// The player position handed to an area test. While aloft it sweeps down from
// his real height in AREA_STEP steps, one per frame, to AREA_BELOW under the
// takeoff height (scratch space after .bss), so boxes on any floor below him
// are found; the latches above keep whatever the sweep finds.
static uint32_t flight_area_pos(uint32_t pos) {
    if (!aloft_now() || g.climb <= 0.0f) return pos;
    if (!is_player_pos(pos)) return pos;
    if (!readable(AREA_SCRATCH, 12) || !readable(pos, 12)) return pos;
    const uint32_t steps = static_cast<uint32_t>((g.climb + AREA_BELOW) / AREA_STEP) + 1;
    const uint32_t k = g.air_frames % (steps + 1);
    if (k == 0) return pos;
    Vec3 p = read_vec(pos);
    const float c = std::min(static_cast<float>(k) * AREA_STEP, g.climb + AREA_BELOW);
    write_vec(AREA_SCRATCH, {p.x - g.up.x * c, p.y - g.up.y * c, p.z - g.up.z * c});
    return AREA_SCRATCH;
}

// ViewCtrl containment 0x1d7ae0, at `mov r1, r0`: r0 points at the player
// position tested against each ViewCtrlArea box.
extern "C" uint32_t sm3dl_flight_view_pos(uint32_t pos, uint32_t) {
    HOOK_TIMER;
    return flight_area_pos(pos);
}

// SwitchKeepOnArea update 0x26d3c8(manager, pos), at `mov r9, r1`: each box
// keeps its switch on while the position is inside, and turns it off
// otherwise. 1-1's far backdrop (FirstMiddleViewA, switch 87) and shallow sea
// (FirstMiddleViewShallow, switch 15) hang off such boxes.
extern "C" uint32_t sm3dl_flight_switch_pos(uint32_t pos) {
    HOOK_TIMER;
    g.keep_player = is_player_pos(pos);
    return flight_area_pos(pos);
}

// Same update, at `cmp r0, #0` right after the box test (r8 = box, r0 =
// inside). While aloft, a box that held the player earlier in this flight
// still counts as holding him, so its switch stays on until he lands.
extern "C" uint32_t sm3dl_flight_switch_keep(uint32_t area, uint32_t inside) {
    HOOK_TIMER;
    if (!g.keep_player || !aloft_now()) return inside;
    int i = 0;
    while (i < g.keep_count && g.keep[i] != area) ++i;
    if (inside) {
        if (i == g.keep_count && g.keep_count < KEEP_MAX) {
            g.keep[g.keep_count++] = area;
            FLOG("keep box %08x on (%d kept), %.0f above takeoff", area, g.keep_count, g.climb);
        }
        return inside;
    }
    if (i < g.keep_count) return 1u;
    // debug: the game is about to switch this box's switch off while aloft
    if (config().log && g.climb > 0.0f) {
        int j = 0;
        while (j < g.off_count && g.off_logged[j] != area) ++j;
        if (j == g.off_count && g.off_count < KEEP_MAX) {
            g.off_logged[g.off_count++] = area;
            FLOG("keep box %08x off (never held the player), %.0f above takeoff", area, g.climb);
        }
    }
    return 0u;
}

// Clip judge 0x1d4034, before `bl 0x3313f8` (r0 = view holder, r1 = actor
// position, r2 = far test flag). The far test hides an actor once its depth
// is past the view's far distance plus its radius; seen from high up that
// made coins and scenery across the level vanish, so while aloft the game's
// test is off and sm3dl_flight_clip applies a longer one (see far_aloft).
extern "C" uint32_t sm3dl_flight_clip_far(uint32_t far_test, uint32_t view_holder, uint32_t) {
    HOOK_TIMER;
    g.clip_view = view_holder;
    g.clip_far_game = far_test != 0;
    if (!aloft_now()) return far_test;
    if (config().log && !g.far_logged && readable(view_holder, 4)) {
        uint32_t view = rd32(view_holder);
        if (readable(view + 88, 4)) {
            float f;
            std::memcpy(&f, recomp_mem + view + 88, 4);
            FLOG("flight: actor draw distance %.0f turned off", f);
            g.far_logged = true;
        }
    }
    return 0;
}

// Same call, s0 = clip radius. Large scenery (radius BIG_RADIUS or more:
// water planes, backdrops) is never culled while aloft: its bounding sphere
// is too small for the flat shapes it covers, so from above the game hid it
// while it was still on screen. Other actors get the climb added, a margin
// for the steeper view. (Builds up to 12 also added the climb to every other
// actor's radius; that let far too much through and slowed flight down.)
extern "C" float sm3dl_flight_clip_radius(float radius) {
    HOOK_TIMER;
    if (!aloft_now()) return radius;
    if (g.climb > 0.0f && radius >= BIG_RADIUS) return NO_CULL_RADIUS;
    return radius;
}

// In-flight draw distance: the view's far distance (view+88) stretched with
// the climb, capped at Config::far_max times it.
static float far_aloft(uint32_t view) {
    float f = 2000.0f;
    if (readable(view + 88, 4)) std::memcpy(&f, recomp_mem + view + 88, 4);
    const Config &c = config();
    return std::min(f + c.far_per_climb * std::max(g.climb, 0.0f), f * std::max(c.far_max, 1.0f));
}

// Clip judge 0x1d4034 after the frustum test, at `cmp r0, #0` (r0 != 0 =
// clipped, r4 = clip info, [info] = actor, [info+4] = position, +8 radius).
// The judge hides the actor through vtable +40 when r0 != 0 and shows it again
// through +44. Seen from high above, the frustum test hid coins that were still
// on screen (1-1's high platform coins, depth ~1000-3300 in front of the
// camera), so while Mario is above his takeoff height an actor in front of the
// camera, inside the view frustum widened CLIP_SIDE times sideways and CLIP_UP
// times vertically, and within the in-flight draw distance is not clipped
// (build 11 kept everything in front, which drew far too much). "side" in the
// log is how much wider the frustum would need to be (1 = on the edge).
extern "C" uint32_t sm3dl_flight_clip(uint32_t info, uint32_t clipped) {
    HOOK_TIMER;
    if (!g.aloft || !readable(info, 24)) return clipped;
    uint32_t actor = rd32(info);
    float radius = 0.0f, nearc = 0.0f, depth = 0.0f;
    std::memcpy(&radius, recomp_mem + info + 8, 4);
    std::memcpy(&nearc, recomp_mem + info + 12, 4);
    uint32_t posp = rd32(info + 4);
    uint32_t view = readable(g.clip_view, 4) ? rd32(g.clip_view) : 0;
    Vec3 pos{};
    bool have_depth = false;
    float kx = 0.0f, ky = 0.0f;  // widening the frustum would need to show it
    if (view && readable(view, 64) && readable(posp, 12)) {
        pos = read_vec(posp);
        Vec3 eye = read_vec(view + 36);
        Vec3 rel{pos.x - eye.x, pos.y - eye.y, pos.z - eye.z};
        depth = dot(read_vec(view + 24), rel);
        float s[4];
        std::memcpy(s, recomp_mem + view + 48, sizeof s);
        // horizontally the plain radius, vertically a margin growing with the climb
        const float ax = std::fabs(dot(read_vec(view + 0), rel)) - s[1] * radius;
        const float ay = std::fabs(dot(read_vec(view + 12), rel)) - s[3] * (radius + std::clamp(g.climb, 0.0f, config().climb_margin));
        const float d = std::max(depth, 1.0f);
        kx = s[0] > 0.0f ? ax / (s[0] * d) : 0.0f;
        ky = s[2] > 0.0f ? ay / (s[2] * d) : 0.0f;
        have_depth = true;
    }
    uint32_t result = clipped;
    const bool aloft = have_depth && aloft_now();
    // only actors the game itself would distance-cull: it skips the far test for
    // an actor whose ViewId flag is on (Mario is in its ViewCtrlArea). 4-1's sky
    // bonus (ViewId 50: every coin, trampoline and the cloud) is seen from far
    // away, so ignoring that flag hid it all while aloft.
    const bool past_far = aloft && g.clip_far_game && radius < BIG_RADIUS && depth > far_aloft(view) + radius;
    if (!clipped && past_far) {
        result = 1;
        ++g.clip_far_count;
    } else if (clipped && aloft && !past_far && g.climb > 0.0f && depth > -radius
               && kx <= CLIP_SIDE && ky <= config().clip_up) {
        result = 0;
        ++g.clip_forced;
    }
    if (config().log && readable(actor + 85, 1)) {
        bool was = rd8(actor + 85) != 0;
        if (was != (result != 0))
            FLOG("%s actor %08x (radius %.0f, near %.0f) depth %.0f side %.2f / %.2f at %.0f %.0f %.0f, %.0f above takeoff%s",
                 result ? "clip" : "unclip", actor, radius, nearc, depth, kx, ky, pos.x, pos.y, pos.z, g.climb,
                 clipped && !result ? " (game wanted it clipped)" : "");
    }
    return result;
}

// ---- flight animation -----------------------------------------------------
// While the flight window is open (full P-meter takeoff, 4.25 s of taps) Mario
// plays "Flight", or 1 flight in 4 "FlightB" (FallSlowly with the legs tucked back, built by
// tools/build_flight_anim.py into the mod's MarioAnimation.szs) in whatever air
// state he is in (jump, fall, FallSlowly); once the window closes he goes back
// to FallSlowly (or Fall when not holding A).
// On 3DS: one pointer swap in the FallSlowly start function plus one call to the
// player's anim-by-name method from the end of the shared air control.
namespace {
constexpr uint32_t FLIGHT_NAME = 0x472f80;     // "Flight\0" in the spare page after .bss
constexpr uint32_t FALLSLOWLY_NAME = 0x1b8edc; // the game's own "FallSlowly" string
constexpr uint32_t FALL_NAME = 0x2592d4;       // the game's own "Fall" string
// FallSlowly action vtable pointer as stored in the object (ctor 0x1b9054 loads
// it from 0x1b907c). 0x3d1100 is 3 entries in (the update/start slots), not the vptr.
constexpr uint32_t FALLSLOWLY_VTBL = 0x3d10f4;
constexpr uint32_t SAFESTRING_VTBL = 0x3d9c3c; // sead::SafeString vtable, as in 0x1b8e70

bool flight_anim_ok() {
    static const bool ok = [] {
        if (!env_flag("SM3DL_FLIGHT_ANIM", true)) return false;
        std::error_code ec;
        auto f = platform::data_dir() / "mods" / "0004000000053f00" / "romfs" / "ObjectData" /
                 "MarioAnimation.szs";
        bool have = std::filesystem::exists(f, ec);
        if (!have) FLOG("no Flight anim (%s missing): FallSlowly stays", f.string().c_str());
        return have;
    }();
    return ok;
}

bool want_flight_anim() {
    return config().enabled && flight_anim_ok() && g.flying && clock_type::now() < g.flight_end;
}

// "Flight" or "FlightB" for this flight, written into the spare page (8 bytes)
uint32_t flight_name() {
    if (!readable(FLIGHT_NAME, 8)) return 0;
    static const char names[2][8] = {"Flight", "FlightB"}; // zero-padded to 8
    const char *n = names[g.aggressive];
    if (std::memcmp(recomp_mem + FLIGHT_NAME, n, 8) != 0)
        std::memcpy(recomp_mem + FLIGHT_NAME, n, 8);
    return FLIGHT_NAME;
}

uint32_t anim_state = 0;     // air state whose anim we set to "Flight"
uint32_t last_state = 0;     // air state seen last frame
clock_type::time_point anim_last_air{};

// player->playAnim(SafeString{name}): [vtbl+8](player, &str), as the actions do.
// The string goes below sp; every register is restored so the hook is invisible.
bool play_anim(Ctx *ctx, uint32_t state, uint32_t name, uint32_t ret) {
    uint32_t player = chain(state, {4, 4});
    if (!name || !player || !readable(player, 4)) return false;
    uint32_t vt = rd32(player);
    if (!readable(vt + 8, 4)) return false;
    uint32_t target = rd32(vt + 8);
    static bool logged = false;
    if (!logged) {
        logged = true;
        FLOG("anim: player %08x vtable %08x play method %08x", player, vt, target);
    }
    Ctx saved = *ctx;
    uint32_t sp = (ctx->r[13] - 16) & ~7u;
    wr32(sp, SAFESTRING_VTBL);
    wr32(sp + 4, name);
    ctx->r[0] = player;
    ctx->r[1] = sp;
    ctx->r[13] = sp;
    ctx->r[14] = ret;
    recomp_call_indirect(ctx, target);
    *ctx = saved;
    return true;
}
} // namespace

// FallSlowly start 0x1b8e80: r2 = the anim name about to be played
extern "C" uint32_t sm3dl_flight_anim_start(uint32_t state, uint32_t name) {
    HOOK_TIMER;
    uint32_t f = want_flight_anim() ? flight_name() : 0;
    if (f) {
        anim_state = state;
        FLOG("anim: Flight (FallSlowly start)");
        return f;
    }
    return name;
}

// end of the shared air control (every air state, every frame), after
// sm3dl_flight_air: r4 = the air state
extern "C" void sm3dl_flight_anim_air(Ctx *ctx, uint32_t ret) {
    HOOK_TIMER;
    p_sound_update(ctx, ret);
    p_meter_hud_update(ctx, ret);
    uint32_t state = ctx->r[4];
    auto now = clock_type::now();
    static uint32_t anim_mark = 0;
    bool new_air = !air_recent(anim_last_air, anim_mark, now);
    anim_last_air = now;
    anim_mark = g.ground_calls;
    if (new_air) anim_state = last_state = 0;
    bool changed = state != last_state;
    last_state = state;
    if (changed && anim_state != state) anim_state = 0; // a new state played its own anim

    bool want = want_flight_anim();
    if (want && anim_state != state) {
        if (play_anim(ctx, state, flight_name(), ret)) {
            anim_state = state;
            FLOG("anim: Flight (state %08x)", state);
        }
    } else if (!want && anim_state == state && state) {
        uint32_t vt = readable(state, 4) ? rd32(state) : 0;
        bool slow = vt == FALLSLOWLY_VTBL;
        play_anim(ctx, state, slow ? FALLSLOWLY_NAME : FALL_NAME, ret);
        anim_state = 0;
        FLOG("anim: %s (state %08x vtable %08x)", slow ? "FallSlowly" : "Fall", state, vt);
    }
}

// ---- binds: goal pole, pipes, warps -----------------------------------------
// rp::startBindPlayer 0x2786ac hands Mario to an object (goal pole, pipes, warp
// doors/cubes/boxes, cannons...). Those end the run: the P-meter drops to 0,
// flight ends and the P sound stops (the ground and air hooks do not run while
// bound, so they could not stop it). Bounces and climbs keep the meter.
// On 3DS: one call from the start of that function.
extern "C" void sm3dl_flight_bind(Ctx *ctx, uint32_t ret) {
    HOOK_TIMER;
    if (!config().enabled) return;
    uint32_t caller = ctx->r[14] - 4;
    bool keep = caller == 0x127350    // Trampoline
             || caller == 0x147278    // BlockNoteSuper launch
             || caller == 0x147ddc    // BlockNote
             || caller == 0x1772a4    // tree climb
             || caller == 0x2d9264;   // pole / rope
    FLOG("bind from %08x: %s", caller, keep ? "P-meter kept" : "P-meter reset");
    if (keep) return;
    g.pmeter = 0.0;
    g.flying = false;
    g.measuring = false;
    g.flight_end = clock_type::now();
    p_sound_update(ctx, ret);
    p_meter_hud_update(ctx, ret);
}

// ---- autoscroll edge: push instead of kill ----------------------------------
// FrameOutChecker (execute 0x35ee74) tests the player against the camera
// frustum it keeps at [this+96] (right axis +0, up +12, forward +24, eye +36,
// half-width slope +48 / margin factor +52, half-height +56 / +60) with a 100
// unit margin: left edge always, right edge if [this+105], bottom if [this+106].
// Out for 30 game frames ([this+100]) kills him (0x2d19a0).
// SMB3 instead: the screen edge is a wall that pushes him along. At 0x35ef54
// (a test failed) a left/right miss moves him back inside along the camera's
// horizontal right axis and clears the counter. A wall in the way stops the
// push, he falls further behind, and past SQUISH units the original count
// runs out: squished. Bottom misses (falling off) keep the original kill.
// On 3DS: one call on that failure branch, same math in the patch.
namespace {
constexpr float FRAME_MARGIN = 100.0f; // the game's own margin, just off screen
constexpr float PUSH_MAX = 60.0f;      // per game frame (30 Hz), more than any run speed
constexpr float SQUISH = 150.0f;       // further out than this: not pushed, the count runs

} // namespace

extern "C" void sm3dl_frame_out(Ctx *ctx) {
    HOOK_TIMER;
    if (!config().enabled) return;
    uint32_t self = ctx->r[4];
    if (!readable(self + 96, 12)) return;
    uint32_t f = rd32(self + 96);
    uint32_t player = game_player();
    if (!player || !readable(f, 64)) return;
    uint32_t pos_at = rd32(player + 20) + 4;
    if (!readable(pos_at, 12)) return;
    Vec3 pos = read_vec(pos_at), right = read_vec(f), up = read_vec(f + 12), fwd = read_vec(f + 24),
         eye = read_vec(f + 36);
    float slope_w = rd_f32(f + 48), margin_w = rd_f32(f + 52);
    float slope_h = rd_f32(f + 56), margin_h = rd_f32(f + 60);
    Vec3 d{pos.x - eye.x, pos.y - eye.y, pos.z - eye.z};
    float depth = dot(fwd, d), side = dot(right, d), height = dot(up, d);
    float half_w = slope_w * depth + margin_w * FRAME_MARGIN;
    float half_h = slope_h * depth + margin_h * FRAME_MARGIN;
    if (rd8(self + 106) && height < -half_h) return; // fell below the screen: original kill
    float need = 0.0f; // signed change of `side` that brings him back inside
    if (side < -half_w) need = -half_w - side;
    else if (rd8(self + 105) && side > half_w) need = half_w - side;
    if (need == 0.0f) return;
    Vec3 h{right.x, 0.0f, right.z}; // push horizontally along the screen
    float hl = std::sqrt(h.x * h.x + h.z * h.z);
    float along = hl > 0.0f ? dot(right, h) / hl : 0.0f;
    if (along < 0.3f) return;
    if (std::fabs(need) > SQUISH) {
        FLOG("frame out: %.0f behind the edge, squish count %u", std::fabs(need), rd32(self + 100) + 1);
        return;
    }
    float move = std::clamp(need / along, -PUSH_MAX, PUSH_MAX);
    pos.x += h.x / hl * move;
    pos.z += h.z / hl * move;
    write_vec(pos_at, pos);
    // the pose is a copy of the player's real position. Not found by offset yet:
    // every other exact copy of the old position near the player object gets the
    // same push, and the log names them (to pick the right one for the 3DS patch).
    Vec3 old{pos.x - h.x / hl * move, pos.y, pos.z - h.z / hl * move};
    uint32_t found[8];
    int n = 0;
    uint32_t lo = player > 0x400000 ? player - 0x400000 : 0, hi = player + 0x400000;
    for (uint32_t page = lo & ~0xfffu; page < hi && n < 8; page += 0x1000) {
        if (!mem::is_committed(page)) continue;
        for (uint32_t a = page; a < page + 0x1000 - 12 && n < 8; a += 4) {
            if (a != pos_at && std::memcmp(recomp_mem + a, &old, 12) == 0) found[n++] = a;
        }
    }
    for (int i = 0; i < n; i++) write_vec(found[i], pos);
    static uint32_t pushes = 0;
    if (pushes++ % 15 == 0) {
        char list[160] = "";
        for (int i = 0, k = 0; i < n; i++)
            k += std::snprintf(list + k, sizeof list - k, " %08x(P%+d)", found[i], int(found[i] - player));
        FLOG("frame out: pushed %.1f (%.0f behind), %d copies:%s", move, std::fabs(need), n, list);
    }
    wr32(self + 100, 0xffffffffu); // the branch adds 1: count back to 0
}

// Star timer, 0x19f6ec `sub r1, r0, #1` in the star update 0x19f67c: r4 = star
// state S = [[[player+40]+116]+84], r0 = ticks left ([S+28]). P stretches the
// star: each tick adds p/(1+p) to an accumulator and each whole unit cancels one
// tick's decrement, so at a steady P the star lasts T*(1+p): half P = 1.5x,
// full P the whole time = 2x. Never at 15, where the game plays the power-down
// warning, or it would play twice.
extern "C" void sm3dl_star_tick(Ctx *ctx) {
    HOOK_TIMER;
    if (!config().enabled) return;
    uint32_t star = ctx->r[4];
    static bool warned = false, seen = false;
    if (!seen) FLOG("star tick hook running (S %08x)", star);
    seen = true;
    if (star != star_state()) {
        if (!warned) FLOG("star tick: S %08x is not the player's (%08x), ignored", star, star_state());
        warned = true;
        return;
    }
    static double acc = 0.0;
    static uint32_t last = 0, ticks = 0, extended = 0;
    uint32_t left = ctx->r[0];
    if (left > last + 1) { // a new star (or a second one grabbed)
        if (ticks) FLOG("star ended: %u ticks, %u added by P", ticks, extended);
        FLOG("star start: %u ticks, P-meter %.2f", left, g.pmeter);
        acc = 0.0; ticks = extended = 0;
    }
    ++ticks;
    double p = std::clamp(g.pmeter, 0.0, 1.0);
    acc += p / (1.0 + p);
    if (acc >= 1.0 && left > 16) {
        acc -= 1.0;
        ctx->r[0] = left + 1; // this tick's decrement leaves the timer where it was
        ++extended;
    }
    last = ctx->r[0] - 1;
    if (last == 0) {
        FLOG("star ended: %u ticks, %u added by P", ticks, extended);
        ticks = extended = 0;
    }
}

// ---- testing: fixed reserve item -------------------------------------------
// The reserve (touch-screen) item is PlayerRecord+8 (1 Super Mushroom, 2 Fire
// Flower, 3 Super Leaf, 4 statue leaf, 5 Boomerang Flower, 6 P-Wing). Using it
// sets the record to 0 and the button (ButtonItemStock) to its NoItem nerve,
// which it only leaves through ButtonItemStock_setGot. With SM3DL_TEST_STOCK set,
// the NoItem exe 0x35e734 (r1 = nerve keeper, [r1] = button) refills it after
// TEST_STOCK_DELAY frames the way a stocked pickup does, through the ItemStocker's
// got handler 0x255c78 (record, setGot 0x1589e8, then the item flies into the
// slot; setting the record and setGot alone left the button stuck in Got).
namespace {
constexpr uint32_t GET_SCENE_OBJ = 0x2775c0;  // (id); the ItemStocker is id 18, minus 8
constexpr uint32_t STOCKER_GOT = 0x255c78;    // (stocker, item, &world pos, 0), as the pickups call it
constexpr uint32_t BUTTON_ITEM_STOCK_VTBL = 0x3c9d48; // stored by its ctor 0x158a08
constexpr int TEST_STOCK_DELAY = 30; // game frames empty before the refill (1 s)
} // namespace

extern "C" void sm3dl_test_stock(Ctx *ctx, uint32_t ret) {
    const int item = config().test_stock;
    if (item <= 0 || item > 6) return;
    if (!readable(ctx->r[1], 4)) return;
    uint32_t button = rd32(ctx->r[1]);
    if (!readable(button, 64) || rd32(button) != BUTTON_ITEM_STOCK_VTBL) return; // the exe is shared
    static uint32_t last_button = 0;
    static int empty_frames = 0;
    if (button != last_button) { last_button = button; empty_frames = 0; }
    if (++empty_frames < TEST_STOCK_DELAY) return;
    empty_frames = 0;
    // the full pickup path: record, button "Got", and the item flying into the
    // slot (that animation is what moves the button on to Get / Wait)
    uint32_t stocker = guest_call(ctx, GET_SCENE_OBJ, ret, 18);
    if (stocker) stocker -= 8;
    uint32_t player = game_player();
    if (!stocker || !readable(stocker + 12, 4) || rd32(stocker + 12) != button || !player) {
        FLOG("test: reserve refill skipped (stocker %08x, button %08x)", stocker, button);
        return;
    }
    guest_call(ctx, STOCKER_GOT, ret, stocker, uint32_t(item), rd32(player + 20) + 4, 0);
    FLOG("test: reserve refilled with item %d (button %08x)", item, button);
}

// ---- testing: star coins ----------------------------------------------------
// The save slot's star coin count is a s16 at slot+64, read inline (course
// unlock check 0x25b754 `ldrsh r0, [r4, #64]`, getter 0x26c268) and capped at
// 999. With SM3DL_TEST_STAR_COINS=n the world map's unlock check (always the
// file being played; the getter may also run for every file on the file-select
// screen) adds n to the stored count the first time it runs; the game saves it with the file. STAR_COIN_MARKER (next to the
// exe when started from the launcher) records that it was given, so later
// launches do not add it again. Delete the marker to give another n.
namespace {
constexpr const char *STAR_COIN_MARKER = "test_star_coins_given.txt";
}

extern "C" void sm3dl_test_star_coins(uint32_t slot) {
    const int add = config().test_star_coins;
    static bool done = false;
    if (done || add <= 0 || !readable(slot + 64, 2)) return;
    done = true;
    if (FILE *f = std::fopen(STAR_COIN_MARKER, "r")) {
        std::fclose(f);
        FLOG("test: star coins already given (%s exists)", STAR_COIN_MARKER);
        return;
    }
    int16_t v;
    std::memcpy(&v, recomp_mem + slot + 64, 2);
    const int16_t now = int16_t(std::clamp(int(v) + add, 0, 999));
    std::memcpy(recomp_mem + slot + 64, &now, 2);
    if (FILE *f = std::fopen(STAR_COIN_MARKER, "w")) {
        std::fprintf(f, "SM3DL_TEST_STAR_COINS gave %d star coins (%d -> %d). Delete this file to give them again.\n",
                     add, int(v), int(now));
        std::fclose(f);
    }
    FLOG("test: star coins %d -> %d (slot %08x)", int(v), int(now), slot);
}
