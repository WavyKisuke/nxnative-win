// Guest address-space block sizing (hle_svc.c mem_init_once), split out so the iOS cap is unit-tested (tests/t_guest_as.c).
// The block is 256 MB in front (modules) + alias region + stack region + heap region. A profile may carry a Mac
// bring-up layout (a 64 GB alias region, profile_guess.py's Unreal rule); on iOS a single reservation over 6 GiB
// fails without the extended-virtual-addressing entitlement, which a sideloaded unsigned IPA cannot rely on, and
// 5 GiB is the total proven on a phone beside Metal (docs/reference/memory.md). So on iOS the alias region is
// capped to what fits the proven block -- never the stack or the heap: the front, stack and a 128 MB heap keep
// their sizes, and the game's own oversized address regions are made to fit inside the alias region by the
// StandardAllocator gate and the profile's game_args cap, as in every other virtual-address-memory profile.
#pragma once
#include <stddef.h>
#include <stdint.h>

#define DM_GUEST_AS_FRONT 0x10000000ull   // 256 MB before the alias region
#define DM_GUEST_AS_HEAP_MIN 0x8000000ull // 128 MB of heap region kept when the alias region is capped
#define DM_IOS_GUEST_AS_MAX 0x140000000ull // 5 GiB: proven on a phone; 6 GiB reserves, 7 GiB fails (no entitlement)

// The block size to reserve; *alias_out is the alias region inside it, *capped_out whether iOS capped it.
// Returns 0 when even the front + stack + minimum heap cannot fit the iOS block (a profile error, not an mmap).
static inline uint64_t dm_guest_as_size(uint64_t reserve, uint64_t alias_profile, uint64_t alias_env,
                                        uint64_t stack, int ios, uint64_t *alias_out, int *capped_out) {
    uint64_t alias = alias_env ? alias_env : alias_profile;
    uint64_t total = reserve - alias_profile + alias;
    *capped_out = 0;
    if (ios && total > DM_IOS_GUEST_AS_MAX) {
        uint64_t room = DM_IOS_GUEST_AS_MAX - DM_GUEST_AS_FRONT - stack - DM_GUEST_AS_HEAP_MIN;
        if (DM_IOS_GUEST_AS_MAX <= DM_GUEST_AS_FRONT + stack + DM_GUEST_AS_HEAP_MIN || room < DM_GUEST_AS_FRONT)
            return 0;
        alias = room;
        total = DM_IOS_GUEST_AS_MAX;
        *capped_out = 1;
    }
    *alias_out = alias;
    return total;
}
