// Keep high-frequency Unicorn callbacks out of Python. Each touched page
// records a read mask and the longest block starting at each byte.
#include <stdint.h>
#include <string.h>
#include <unicorn/unicorn.h>

struct coverage {
    uint8_t read[4096];
    uint16_t block[4096];
};

struct cache {
    unsigned budget;
    struct coverage *(*allocate)(uint64_t);
    struct { uint64_t page; struct coverage *data; } slots[4096];
};

static struct coverage *lookup(struct cache *c, uint64_t addr) {
    uint64_t page = addr & ~4095ULL;
    unsigned slot = page * 0x9e3779b97f4a7c15ULL >> 52;
    for (int i = 0; i < 8 && c->slots[slot].data; i++) {
        if (c->slots[slot].page == page) return c->slots[slot].data;
        slot = (slot + 1) & 4095;
    }
    c->slots[slot].page = page;
    c->slots[slot].data = c->allocate(page);
    return c->slots[slot].data;
}

static void read_mem(uc_engine *uc, uc_mem_type type, uint64_t addr, int size, int64_t value, void *ctx) {
    while (size > 0) {
        int off = addr & 4095, n = size < 4096 - off ? size : 4096 - off;
        memset(lookup(ctx, addr)->read + off, 255, n);
        size -= n;
        addr += n;
    }
}

static void block(uc_engine *uc, uint64_t pc, uint32_t size, void *ctx) {
    struct cache *c = ctx;
    if (!c->budget--) {
        uc_emu_stop(uc);
        return;
    }
    uint16_t *at = &lookup(ctx, pc)->block[pc & 4095];
    if (*at < size) *at = size > 4096 ? 4097 : size;
}

int attach(uc_engine *uc, struct cache *c, struct coverage *(*allocate)(uint64_t)) {
    uc_hook hook;
    c->allocate = allocate;
    int err = uc_hook_add(uc, &hook, UC_HOOK_MEM_READ, read_mem, c, 1, 0);
    return err ? err : uc_hook_add(uc, &hook, UC_HOOK_BLOCK, block, c, 1, 0);
}

size_t cache_size(void) { return sizeof(struct cache); }
