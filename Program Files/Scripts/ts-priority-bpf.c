// SPDX-License-Identifier: GPL-2.0
/*
 * Socket-level connect() marking for Throne TUN and Tailscale coexistence.
 *
 * nftables output hooks run after connect() has already selected the initial
 * route from sk->sk_mark == 0. When a Tailscale exit node is active (table 52,
 * pref 5270, MTU 1280), connect() latches MSS=1228 and a tailscale0 source IP
 * before nftables reroutes the packets to throne-tun (MTU 1500), breaking
 * TLS 1.3 bursts on throne-tun. Marking the socket in cgroup/connect{4,6} lets
 * connect() resolve table 2022 directly while keeping unmarked `ip route get`
 * queries observing tailscale0 at pref 5270.
 */

#include <linux/bpf.h>
#include <linux/in.h>
#include <linux/in6.h>
#include <asm-generic/socket.h>
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_endian.h>

#define MARK_TUN    0x00002023u
#define MARK_BYPASS 0x00002024u
#define MARK_THRONE 0x00002025u

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, 1024);
	__type(key, __u64);
	__type(value, __u32);
} cgroup_marks SEC(".maps");

static __always_inline int is_managed_mark(__u32 mark)
{
	return mark == 0 || mark == MARK_TUN || mark == MARK_BYPASS || mark == MARK_THRONE;
}

static __always_inline int classify_v4(__u32 ip4_be, __u32 proto, __u32 dport_be,
				       __u32 *out_mark)
{
	__u32 ip = bpf_ntohl(ip4_be);

	if (ip == 0 ||
	    (ip & 0xff000000u) == 0x7f000000u ||
	    (ip & 0xffff0000u) == 0xa9fe0000u ||
	    (ip & 0xf0000000u) == 0xe0000000u ||
	    ip == 0xffffffffu) {
		*out_mark = 0;
		return 1;
	}
	if ((ip & 0xffc00000u) == 0x64400000u) {
		*out_mark = MARK_BYPASS;
		return 1;
	}
	if (proto == IPPROTO_UDP && dport_be == bpf_htons(123)) {
		*out_mark = MARK_BYPASS;
		return 1;
	}
	*out_mark = MARK_TUN;
	return 0;
}

static __always_inline void apply_mark(struct bpf_sock_addr *ctx, __u32 target_mark)
{
	struct bpf_sock *sk = ctx->sk;
	__u32 cur_mark;

	if (!sk || sk->bound_dev_if != 0)
		return;
	cur_mark = sk->mark;
	if (!is_managed_mark(cur_mark))
		return;
	if (cur_mark != target_mark)
		bpf_setsockopt(ctx, SOL_SOCKET, SO_MARK, &target_mark, sizeof(target_mark));
}

static __always_inline __u32 resolve_target(__u32 dst_mark, int special)
{
	__u64 cg_id = bpf_get_current_ancestor_cgroup_id(5);
	__u32 *cg_mark = cg_id ? bpf_map_lookup_elem(&cgroup_marks, &cg_id) : 0;

	if (cg_mark) {
		if (*cg_mark == MARK_BYPASS)
			return MARK_BYPASS;
		if (*cg_mark == MARK_THRONE)
			return special ? dst_mark : MARK_THRONE;
	}
	return dst_mark;
}

SEC("cgroup/connect4")
int ts_connect4(struct bpf_sock_addr *ctx)
{
	__u32 dst_mark = 0;
	int special = classify_v4(ctx->user_ip4, ctx->protocol, ctx->user_port, &dst_mark);

	apply_mark(ctx, resolve_target(dst_mark, special));
	return 1;
}

SEC("cgroup/connect6")
int ts_connect6(struct bpf_sock_addr *ctx)
{
	__u32 w0 = bpf_ntohl(ctx->user_ip6[0]);
	__u32 w1 = bpf_ntohl(ctx->user_ip6[1]);
	__u32 w2 = bpf_ntohl(ctx->user_ip6[2]);
	__u32 w3 = bpf_ntohl(ctx->user_ip6[3]);
	__u32 dst_mark = 0;
	int special = 0;

	if (w0 == 0 && w1 == 0 && w2 == 0x0000ffffu) {
		special = classify_v4(ctx->user_ip6[3], ctx->protocol, ctx->user_port, &dst_mark);
	} else if ((w0 == 0 && w1 == 0 && w2 == 0 && (w3 == 0 || w3 == 1)) ||
		   (w0 & 0xffc00000u) == 0xfe800000u ||
		   (w0 & 0xff000000u) == 0xff000000u) {
		dst_mark = 0;
		special = 1;
	} else if (w0 == 0xfd7a115cu && (w1 & 0xffff0000u) == 0xa1e00000u) {
		dst_mark = MARK_BYPASS;
		special = 1;
	} else if (ctx->protocol == IPPROTO_UDP && ctx->user_port == bpf_htons(123)) {
		dst_mark = MARK_BYPASS;
		special = 1;
	} else {
		dst_mark = MARK_TUN;
	}

	apply_mark(ctx, resolve_target(dst_mark, special));
	return 1;
}

char LICENSE[] SEC("license") = "GPL";
