/* 3DS build of the flight mod: the register frame a hook trampoline saves
   (tools/build_3ds_payload.py) and guest memory access, which on the console is
   plain memory. Field names match the PC recomp's Ctx for the fields the hooks use. */
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct Ctx {
    uint32_t r[16]; /* r13 = sp at the hooked instruction, r15 = its address */
    uint32_t cpsr;  /* flags restored after the hook */
    uint32_t fpscr;
    uint32_t s[16]; /* s0-s15 */
} Ctx;

typedef uint32_t __attribute__((may_alias)) u32a;
typedef uint16_t __attribute__((may_alias)) u16a;

static inline uint32_t rd32(uint32_t a) { return *(const volatile u32a *)(uintptr_t)a; }
static inline uint32_t rd16(uint32_t a) { return *(const volatile u16a *)(uintptr_t)a; }
static inline uint32_t rd8(uint32_t a) { return *(const volatile uint8_t *)(uintptr_t)a; }
static inline void wr32(uint32_t a, uint32_t v) { *(volatile u32a *)(uintptr_t)a = v; }
static inline void wr16(uint32_t a, uint32_t v) { *(volatile u16a *)(uintptr_t)a = (uint16_t)v; }
static inline void wr8(uint32_t a, uint32_t v) { *(volatile uint8_t *)(uintptr_t)a = (uint8_t)v; }
static inline float get_f32(const Ctx *ctx, int n) { float f; __builtin_memcpy(&f, &ctx->s[n], 4); return f; }
static inline void set_f32(Ctx *ctx, int n, float f) { __builtin_memcpy(&ctx->s[n], &f, 4); }

#ifdef __cplusplus
}
#endif
