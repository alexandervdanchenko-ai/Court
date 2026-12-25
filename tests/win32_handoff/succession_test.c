#ifdef NDEBUG
#error Enable assertions
#endif
#include <assert.h>
#include <stdio.h>
#include "succession_policy.h"
static void trace(int *v, int first_bad)
{
    enum succession s = WAIT_READY;
    struct evidence e = {v[0], v[1], v[2], v[3], v[4]};
    assert(grant_once(&s, e) == (first_bad >= 5));
    assert(acknowledge(&s, v[5], v[6], v[7]) == (first_bad >= 8));
    assert(accept_successor(&s, v[8], v[9], v[10], v[11]) == (first_bad == 12));
    assert(s == (first_bad == 12 ? ACCEPTED : BLOCKED));
    assert(!grant_once(&s, e));
    assert(!acknowledge(&s, 1, 1, 1));
    assert(!accept_successor(&s, 1, 1, 1, 1));
}
int main(void)
{
    int v[12];
    for (int i = 0; i < 12; ++i) v[i] = 1;
    trace(v, 12);
    for (int i = 0; i < 12; ++i) {
        for (int bad = -1; bad <= 2; ++bad) {
            if (bad == 1) continue;
            v[i] = bad;
            trace(v, i);
        }
        v[i] = 1;
    }
    struct evidence good = {1,1,1,1,1};
    enum succession s = WAIT_READY;
    assert(!acknowledge(&s, 1, 1, 1) && s == BLOCKED);
    s = WAIT_READY;
    assert(grant_once(&s, good) && !grant_once(&s, good) && s == BLOCKED);
    s = GRANT_SENT;
    assert(!accept_successor(&s, 1,1,1,1) && s == BLOCKED);
    s = ACKED;
    assert(!acknowledge(&s, 1,1,1) && s == BLOCKED);
    puts("succession policy PASS: 12 inputs x 3 failures, 1 success, 4 order violations");
    return 0;
}
