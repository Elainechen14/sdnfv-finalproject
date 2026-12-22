// SPDX-License-Identifier: GPL-2.0
#include <linux/math64.h>
#include <linux/ktime.h>
#include <net/pkt_sched.h>
#include "tail_purge.h"

static void cap_release(struct Qdisc *sch, struct purge_state *state)
{
	if (state->active)
		pr_info("codel_purge_cap release dev=%s ns=%llu deadline_ns=%llu reject_pkts=%llu reject_bytes=%llu\n",
			qdisc_dev(sch)->name, ktime_get_ns(), state->deadline,
			state->reject_pkts, state->reject_bytes);
	state->active = false;
	state->armed_rates = 0;
	state->deadline = 0;
}

void cap_arm(struct Qdisc *sch, struct purge_state *state, u64 rates)
{
	u32 old_rate = rates >> 32, new_rate = (u32)rates;
	u32 backlog = sch->qstats.backlog;

	cap_release(sch, state);
	state->armed_rates = rates;
	state->cap = max_t(u64, 1514, div64_u64((u64)backlog * new_rate, old_rate));
	state->reject_pkts = 0;
	state->reject_bytes = 0;
	pr_info("codel_purge_cap arm dev=%s ns=%llu pre_bytes=%u cap=%u\n",
		qdisc_dev(sch)->name, ktime_get_ns(), backlog, state->cap);
}

bool cap_reject(struct Qdisc *sch, struct purge_state *state, u32 bytes)
{
	u32 backlog = sch->qstats.backlog;

	if (!state->active)
		return false;
	if (state->deadline && ktime_get_ns() >= state->deadline) {
		cap_release(sch, state);
		return false;
	}
	if (state->tail)
		backlog -= min(backlog, state->tail_bytes);
	if ((u64)backlog + bytes <= state->cap)
		return false;
	state->reject_pkts++;
	state->reject_bytes += bytes;
	return true;
}

void purge_snapshot(struct Qdisc *sch, struct purge_state *state, u32 old, u32 new)
{
	struct sk_buff *skb;
	u64 total, kept = 0, budget;
	u32 count = 0;

	bool enable = state->armed_rates == (((u64)old << 32) | new)
		&& new && new < old;

	cap_release(sch, state);
	state->prefix = 0;
	state->tail = 0;
	state->tail_bytes = 0;
	if (!new || new >= old)
		return;
	state->active = enable;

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
	state->tail_bytes = total - kept;
	if (state->active && !state->tail)
		state->deadline = ktime_get_ns() + 500 * NSEC_PER_MSEC;
	pr_info("codel_purge_cap commit dev=%s ns=%llu bytes=%llu kept=%llu tail=%u cap=%u active=%u\n",
		qdisc_dev(sch)->name, ktime_get_ns(), total, kept, state->tail,
		state->cap, state->active);
}

void purge_before_dequeue(struct Qdisc *sch, struct purge_state *state)
{
	u32 packets = 0, bytes = 0, before = sch->qstats.backlog;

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
	state->prefix = 0;
	state->tail = 0;
	state->tail_bytes = 0;
	if (state->active)
		state->deadline = ktime_get_ns() + 500 * NSEC_PER_MSEC;
	if (packets) {
		qdisc_tree_reduce_backlog(sch, packets, bytes);
		pr_info("codel_purge_cap execute dev=%s ns=%llu packets=%u bytes=%u before=%u after=%u cap=%u deadline_ns=%llu\n",
			qdisc_dev(sch)->name, ktime_get_ns(), packets, bytes, before,
			sch->qstats.backlog, state->cap, state->deadline);
	}
}
