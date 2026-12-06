/* 3DS build of the flight mod: what the PC gets from the C library and the
   recomp runtime. Built with -ffreestanding by tools/build_3ds_payload.py. */
#include <stddef.h>
#include <stdint.h>

/* MOD_DATA (src/mod_platform.h): strings and scratch the game reads */
uint8_t sm3ds_mod_data[0x200] __attribute__((aligned(16)));

/* ---- memory ---- */
void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *a = d;
    const uint8_t *b = s;
    while (n--) *a++ = *b++;
    return d;
}
void *memmove(void *d, const void *s, size_t n) {
    uint8_t *a = d;
    const uint8_t *b = s;
    if (a < b) {
        while (n--) *a++ = *b++;
    } else {
        while (n--) a[n] = b[n];
    }
    return d;
}
void *memset(void *d, int c, size_t n) {
    uint8_t *a = d;
    while (n--) *a++ = (uint8_t)c;
    return d;
}
int memcmp(const void *x, const void *y, size_t n) {
    const uint8_t *a = x, *b = y;
    for (; n; n--, a++, b++)
        if (*a != *b) return *a - *b;
    return 0;
}
void __aeabi_memcpy(void *d, const void *s, size_t n) { memcpy(d, s, n); }
void __aeabi_memcpy4(void *d, const void *s, size_t n) { memcpy(d, s, n); }
void __aeabi_memcpy8(void *d, const void *s, size_t n) { memcpy(d, s, n); }
void __aeabi_memmove(void *d, const void *s, size_t n) { memmove(d, s, n); }
void __aeabi_memmove4(void *d, const void *s, size_t n) { memmove(d, s, n); }
void __aeabi_memmove8(void *d, const void *s, size_t n) { memmove(d, s, n); }
void __aeabi_memset(void *d, size_t n, int c) { memset(d, c, n); }
void __aeabi_memset4(void *d, size_t n, int c) { memset(d, c, n); }
void __aeabi_memset8(void *d, size_t n, int c) { memset(d, c, n); }
void __aeabi_memclr(void *d, size_t n) { memset(d, 0, n); }
void __aeabi_memclr4(void *d, size_t n) { memset(d, 0, n); }
void __aeabi_memclr8(void *d, size_t n) { memset(d, 0, n); }

/* ---- integer division (ARMv6 has no divide instruction) ---- */
static uint32_t udiv(uint32_t n, uint32_t d, uint32_t *rem) {
    uint32_t q = 0, r = 0;
    if (!d) { *rem = n; return 0xffffffffu; }
    for (int i = 31; i >= 0; i--) {
        r = (r << 1) | ((n >> i) & 1);
        if (r >= d) { r -= d; q |= 1u << i; }
    }
    *rem = r;
    return q;
}
uint32_t __aeabi_uidiv(uint32_t n, uint32_t d) { uint32_t r; return udiv(n, d, &r); }
uint64_t __aeabi_uidivmod(uint32_t n, uint32_t d) {
    uint32_t r, q = udiv(n, d, &r);
    return ((uint64_t)r << 32) | q;
}
int32_t __aeabi_idiv(int32_t n, int32_t d) {
    uint32_t r, q = udiv(n < 0 ? -(uint32_t)n : (uint32_t)n, d < 0 ? -(uint32_t)d : (uint32_t)d, &r);
    return (n < 0) != (d < 0) ? -(int32_t)q : (int32_t)q;
}
uint64_t __aeabi_idivmod(int32_t n, int32_t d) {
    uint32_t r, q = udiv(n < 0 ? -(uint32_t)n : (uint32_t)n, d < 0 ? -(uint32_t)d : (uint32_t)d, &r);
    int32_t qs = (n < 0) != (d < 0) ? -(int32_t)q : (int32_t)q;
    int32_t rs = n < 0 ? -(int32_t)r : (int32_t)r;
    return ((uint64_t)(uint32_t)rs << 32) | (uint32_t)qs;
}

/* ---- time: svcGetSystemTick, 268111856 Hz ---- */
static uint64_t tick(void) {
    register uint32_t lo __asm__("r0"), hi __asm__("r1");
    __asm__ volatile("svc 0x28" : "=r"(lo), "=r"(hi) : : "memory");
    return ((uint64_t)hi << 32) | lo;
}
double sm3ds_now_s(void) {
    uint64_t t = tick();
    return ((double)(uint32_t)(t >> 32) * 4294967296.0 + (double)(uint32_t)t) / 268111856.0;
}
uint32_t sm3ds_tick_lo(void) { return (uint32_t)tick(); }

/* ---- readable memory: svcQueryMemory, cached for one game frame ---- */
struct Region { uint32_t base, end; };
static struct Region regions[8];
static int region_count, region_next;

void sm3ds_mapped_reset(void) { region_count = 0; }

int sm3ds_mapped(uint32_t addr) {
    for (int i = 0; i < region_count; i++)
        if (addr - regions[i].base < regions[i].end - regions[i].base) return 1;
    register uint32_t r0 __asm__("r0") = 0, r1 __asm__("r1") = 0, r2 __asm__("r2") = addr;
    register uint32_t r3 __asm__("r3"), r4 __asm__("r4"), r5 __asm__("r5");
    __asm__ volatile("svc 0x02" : "+r"(r0), "+r"(r1), "+r"(r2), "=r"(r3), "=r"(r4), "=r"(r5) : : "memory");
    /* r0 result, r1 base, r2 size, r3 permission (bit 0 read), r4 state (0 free) */
    if (r0 != 0 || !(r3 & 1) || r4 == 0 || addr - r1 >= r2) return 0;
    regions[region_next].base = r1;
    regions[region_next].end = r1 + r2;
    region_next = (region_next + 1) & 7;
    if (region_count < 8) region_count++;
    return 1;
}
