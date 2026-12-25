#ifndef HANDOFF_LAB_PROTOCOL
#define HANDOFF_LAB_PROTOCOL
/* Single-threaded owner. Every failure burns this attempt. */
enum phase {
    NEW, PREPARE, SPAWN, CHECK_SUSPENDED, RESUME, READY, RECHECK,
    GRANT, ACK, CHECK_ACK, RELEASE_STARTUP, DRAIN, EXITED, DONE, HOLD
};
typedef int (*action)(void *, enum phase);
static int transfer(enum phase *state, action step, void *owner)
{
    if (!state || *state != NEW || !step || !owner) return 0;
    for (int i = PREPARE; i < DONE; ++i) {
        *state = (enum phase)i;
        if (step(owner, *state) != 1) {
            *state = HOLD;
            return 0;
        }
    }
    *state = DONE;
    return 1;
}
#endif
