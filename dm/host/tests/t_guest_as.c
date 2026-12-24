// The iOS guest address-space cap: an oversized (Mac bring-up) profile must never reach mmap at its profile size.
#include "../guest_as.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    uint64_t alias; int capped;
    // Guilty Gear Strive's imported survey profile: 64.625 GiB block, 64 GiB alias, 256 MB stack.
    uint64_t total = dm_guest_as_size(0x1028000000ull, 0x1000000000ull, 0, 0x10000000ull, 1, &alias, &capped);
    assert(total == 0x140000000ull && alias == 0x118000000ull && capped);   // the proven 5 GiB block, 4.375 GiB alias
    assert(total <= DM_IOS_GUEST_AS_MAX);
    // DM_ALIAS_SIZE (the Mac measurement override) is capped on iOS too.
    total = dm_guest_as_size(0x140000000ull, 0x118000000ull, 0x1000000000ull, 0x10000000ull, 1, &alias, &capped);
    assert(total == 0x140000000ull && alias == 0x118000000ull && capped);
    // On the Mac the same profile and override pass through unchanged.
    total = dm_guest_as_size(0x1028000000ull, 0x1000000000ull, 0, 0x10000000ull, 0, &alias, &capped);
    assert(total == 0x1028000000ull && alias == 0x1000000000ull && !capped);
    // A profile that already fits iOS is untouched there.
    total = dm_guest_as_size(0x140000000ull, 0x118000000ull, 0, 0x10000000ull, 1, &alias, &capped);
    assert(total == 0x140000000ull && alias == 0x118000000ull && !capped);
    // Front + stack + minimum heap over the iOS block is a profile error (0), never a reservation.
    assert(dm_guest_as_size(0x200000000ull, 0x10000000ull, 0, 0x140000000ull, 1, &alias, &capped) == 0);
    puts("t_guest_as ok");
    return 0;
}
