#ifndef CM_SUCCESSION_POLICY
#define CM_SUCCESSION_POLICY
/* One supervisor thread. A sent capability can never be reissued.
   READY is not acceptance, and ACK alone cannot authorize continuation. */
enum succession { WAIT_READY, GRANT_SENT, ACKED, ACCEPTED, BLOCKED };
struct evidence { int drained, old_live, new_verified, writer_held, ready; };
static int grant_once(enum succession *s, struct evidence e)
{
    if (*s != WAIT_READY || e.drained != 1 || e.old_live != 1 ||
        e.new_verified != 1 || e.writer_held != 1 || e.ready != 1) {
        *s = BLOCKED;
        return 0;
    }
    *s = GRANT_SENT;
    return 1;
}
static int acknowledge(enum succession *s, int ack, int verified, int writer)
{
    *s = (*s == GRANT_SENT && ack == 1 && verified == 1 && writer == 1) ? ACKED : BLOCKED;
    return *s == ACKED;
}
static int accept_successor(enum succession *s, int old_gone, int fresh_reply, int verified, int writer)
{
    *s = (*s == ACKED && old_gone == 1 && fresh_reply == 1 &&
          verified == 1 && writer == 1) ? ACCEPTED : BLOCKED;
    return *s == ACCEPTED;
}
#endif
