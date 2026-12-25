#ifdef NDEBUG
#error Protocol tests require assertions
#endif
#include <assert.h>
#include <stdio.h>
#include "protocol.h"
struct trace { int stop, result, calls; };
static int simulate(void *ctx, enum phase at)
{
    static const enum phase order[] = {
        PREPARE, SPAWN, CHECK_SUSPENDED, RESUME, READY, RECHECK,
        GRANT, ACK, CHECK_ACK, RELEASE_STARTUP, DRAIN, EXITED
    };
    struct trace *t = ctx;
    assert(t->calls < (int)(sizeof(order)/sizeof(*order)));
    assert(order[t->calls++] == at);
    return (int)at == t->stop ? t->result : 1;
}
int main(void)
{
    int count = 0;
    for (int stop = PREPARE; stop < DONE; stop++) {
        for (int r = -1; r <= 2; r++) {
            if (r == 1) continue;
            enum phase phase = NEW;
            struct trace t = { stop, r, 0 };
            assert(!transfer(&phase, simulate, &t));
            assert(phase == HOLD && t.calls == stop);
            assert(!transfer(&phase, simulate, &t) && t.calls == stop);
            count++;
        }
    }
    enum phase phase = NEW;
    struct trace t = { 0, 0, 0 };
    assert(transfer(&phase, simulate, &t) && phase == DONE && t.calls == EXITED);
    assert(!transfer(&phase, simulate, &t) && t.calls == EXITED);
    printf("%d fault paths, one success, replay denied\n", count);
    return 0;
}
