#ifndef CM_LAB_PUBLISHER_POLICY
#define CM_LAB_PUBLISHER_POLICY
#include <stdint.h>
#include <string.h>

/* Process-local evidence. No serialized "trusted" field or fallback policy. */
struct publisher_evidence {
    int before, main_mapping, after;
    int32_t trust, closed;
    int provider_state;
    uint32_t secondary, verified_index;
    int one_embedded, pin_configured, chain_matches;
};

static int permit_publisher(const struct publisher_evidence *e)
{
    return e && e->before == 1 && e->main_mapping == 1 && e->after == 1 &&
           e->trust == 0 && e->closed == 0 && e->provider_state == 1 &&
           e->secondary == 0 && e->verified_index == 0 && e->one_embedded == 1 &&
           e->pin_configured == 1 && e->chain_matches == 1;
}

static int exact_leaf(const unsigned char *expected, const unsigned char *actual)
{
    static const unsigned char empty[32] = {0};
    return expected && actual && memcmp(expected, empty, sizeof(empty)) != 0 &&
           memcmp(expected, actual, sizeof(empty)) == 0;
}
#endif
