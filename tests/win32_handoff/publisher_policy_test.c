#ifdef NDEBUG
#error Enable assertions
#endif
#include <assert.h>
#include <stdio.h>
#include "publisher_policy.h"

int main(void)
{
    /* Abstract state only. No WinTrust stub is linked to the Windows probe. */
    const struct publisher_evidence good = {1,1,1,0,0,1,0,0,1,1,1};
    assert(permit_publisher(&good));
    assert(!permit_publisher(NULL));
    unsigned int refused = 0;
#define DENY(field, value) do { struct publisher_evidence e = good; e.field = (value); \
    assert(!permit_publisher(&e)); ++refused; } while (0)
    for (int v = -1; v <= 2; v++) {
        if (v != 1) {
            DENY(before, v); DENY(main_mapping, v); DENY(after, v);
            DENY(provider_state, v); DENY(pin_configured, v); DENY(chain_matches, v);
            DENY(one_embedded, v);
        }
        if (v != 0) {
            DENY(trust, v); DENY(closed, v); DENY(secondary, (uint32_t)v);
            DENY(verified_index, (uint32_t)v);
        }
    }
    unsigned char a[32] = {0}, b[32] = {0};
    assert(!exact_leaf(a,b) && !exact_leaf(NULL,b) && !exact_leaf(a,NULL));
    for (size_t i = 0; i < sizeof(a); ++i) {
        b[i] = 1;
        assert(!exact_leaf(a,b));
        a[i] = 1;
        assert(exact_leaf(a,b));
    }
    printf("policy: %u single faults refused, exact leaf comparisons PASS\n", refused);
    return 0;
}
