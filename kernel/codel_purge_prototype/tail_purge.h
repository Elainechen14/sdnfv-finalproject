#ifndef TAIL_PURGE_H
#define TAIL_PURGE_H
#include <linux/types.h>
#define PURGE_RATE 64
struct Qdisc;
struct purge_state { u32 prefix, tail; };
void purge_snapshot(struct Qdisc *, struct purge_state *, u32, u32);
void purge_before_dequeue(struct Qdisc *, struct purge_state *);
#endif
