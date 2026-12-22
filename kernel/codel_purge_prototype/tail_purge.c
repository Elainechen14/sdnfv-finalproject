// SPDX-License-Identifier: GPL-2.0
#include <linux/math64.h>
#include <net/pkt_sched.h>
#include "tail_purge.h"

void purge_snapshot(struct Qdisc *sch, struct purge_state *state, u32 old, u32 new)
{
	struct sk_buff *skb;
	u64 total, kept = 0, budget;
	u32 count = 0;

	*state = (struct purge_state){};
	if (!new || new >= old)
		return;

	skb_queue_walk(&sch->gso_skb, skb)
		kept += qdisc_pkt_len(skb);
	total = kept;
	for (skb = sch->q.head; skb; skb = skb->next) {
		total += qdisc_pkt_len(skb);
		count++;
	}
	budget = div64_u64(total * new, old);
	for (skb = sch->q.head; skb; skb = skb->next) {
		if (kept && kept + qdisc_pkt_len(skb) > budget)
			break;
		kept += qdisc_pkt_len(skb);
		state->prefix++;
	}
	state->tail = count - state->prefix;
	pr_info("codel_purge snapshot dev=%s bytes=%llu kept=%llu tail=%u\n",
		qdisc_dev(sch)->name, total, kept, state->tail);
}

void purge_before_dequeue(struct Qdisc *sch, struct purge_state *state)
{
	u32 packets = 0, bytes = 0;

	if (state->prefix || !state->tail)
		return;
	while (state->tail) {
		struct sk_buff *skb = __qdisc_dequeue_head(&sch->q);

		if (WARN_ON_ONCE(!skb))
			break;
		state->tail--;
		packets++;
		bytes += qdisc_pkt_len(skb);
		qdisc_qstats_backlog_dec(sch, skb);
		qdisc_qstats_drop(sch);
		kfree_skb(skb);
	}
	*state = (struct purge_state){};
	if (packets) {
		qdisc_tree_reduce_backlog(sch, packets, bytes);
		pr_info("codel_purge execute dev=%s packets=%u bytes=%u\n",
			qdisc_dev(sch)->name, packets, bytes);
	}
}
