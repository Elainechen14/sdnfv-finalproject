#ifndef TAIL_PURGE_H
#define TAIL_PURGE_H
#include <linux/types.h>
#define PURGE_RATE 64
#define CAP_ARM 65
struct Qdisc;
struct purge_state {
	u32 prefix, tail, tail_bytes, cap;
	u64 armed_rates, deadline, reject_pkts, reject_bytes;
	bool active;
};
void purge_snapshot(struct Qdisc *, struct purge_state *, u32, u32);
void purge_before_dequeue(struct Qdisc *, struct purge_state *);
void cap_arm(struct Qdisc *, struct purge_state *, u64);
bool cap_reject(struct Qdisc *, struct purge_state *, u32);
#endif
