{
  config,
  lib,
  pkgs,
  repoRoot,
  ...
}: let
  tsPriorityBpf = pkgs.runCommand "ts-priority-bpf" {} ''
    mkdir -p "$out"
    ${pkgs.llvmPackages.clang-unwrapped}/bin/clang -O2 -g -target bpf -D__TARGET_ARCH_x86 \
      -I${pkgs.libbpf}/include \
      -I${pkgs.linuxHeaders}/include \
      -c ${repoRoot + "/Program Files/Scripts/ts-priority-bpf.c"} \
      -o "$out/ts-priority-bpf.o"
  '';
in {
  imports = [
    ./ntp-wifi.nix
    ./throne.nix
    ./tailscale.nix
  ];

  # Coexistence of Throne TUN, Tailscale exit node, and VM exit-only isolation
  # across all four states (neither on, Tailscale only, Throne only, both on):
  # - Leave Tailscale's table 52 rule (pref 5270) intact so unmarked `ip route get`
  #   queries (used by coding-vm/audit-vm startup and runtime guards) continue to
  #   observe tailscale0 when an exit node is active.
  # - Mark TCP/connected-UDP sockets at connect() time via cgroup/connect{4,6}
  #   eBPF so connect() sees 0x2023 (or 0x2024/0x2025 for @vm_cgroups/@throne_cgroups)
  #   before initial route lookup and picks throne-tun's MTU 1500 / MSS 1448 instead
  #   of latching tailscale0's MTU 1280 / MSS 1228 and rerouting mid-flight.
  # - Mark Throne/ThroneCore (@throne_cgroups) non-tailnet egress with 0x2025 and
  #   route 0x2025 via main (pref 5200/5201) + masquerade on physical NICs so
  #   proxy tunnels, URL tests, and subscription updates never loop into table 2022
  #   (even with auto_redirect off) and never get trapped in Tailscale table 52.
  # - Mark normal host egress with 0x2023 and route 0x2023 through pref 5202/5204/5205
  #   before table 52: DNS (dport 53) jumps straight to table 2022 (5202->5205),
  #   connected non-DNS LAN subnets stay in main (5204), and internet traffic enters
  #   Throne's table 2022 (5205) when throne-tun is up or falls through cleanly to
  #   table 52 (when Tailscale exit node is on) or main (when both are off).
  # - Mark tailnet peers (100.64.0.0/10, fd7a:115c:a1e0::/48), tailscaled sockets
  #   (0x80000), inbound tailscale0 connections, and coding-vm/audit-vm cgroups
  #   with 0x2024 so they always bypass Throne interception.
  # - Enforce a cgroupv2 kill-switch so coding-vm and audit-vm can only leave via
  #   lo (host SSH port-forward) or tailscale0, never throne-tun or physical NICs.
  # NixOS checks nftables rules inside LKL (`lklWithFirewall`), whose kernel lacks
  # `socket cgroupv2` support. Strip those lines in the sandbox check only; the
  # live ruleset keeps them intact and is validated on the host kernel.
  networking.nftables.preCheckRuleset = ''
    sed -i '/socket cgroupv2 level 5 @\(vm\|throne\)_cgroups/d' ruleset.conf
  '';
  networking.nftables.tables.ts-priority = {
    family = "inet";
    content = ''
      set vm_cgroups {
        type cgroupsv2
      }
      set throne_cgroups {
        type cgroupsv2
      }
      chain prerouting_pre {
        type filter hook prerouting priority mangle - 2; policy accept;
        iifname "${config.services.tailscale.interfaceName}" ct direction original counter ct mark set 0x00002024
      }
      chain output_pre {
        type route hook output priority mangle - 2; policy accept;
        socket cgroupv2 level 5 @vm_cgroups counter meta mark set 0x00002024 ct mark set 0x00002024 return
        meta skuid 0 meta mark & 0x00ff0000 == 0x00080000 counter ct mark set 0x00002024 return
        meta nfproto ipv4 ip daddr 100.64.0.0/10 meta mark set 0x00002024 ct mark set 0x00002024 return
        meta nfproto ipv6 ip6 daddr fd7a:115c:a1e0::/48 meta mark set 0x00002024 ct mark set 0x00002024 return
        oifname "lo" return
        fib daddr type local return
        meta mark 0x00002024 return
        meta nfproto ipv4 ip daddr { 127.0.0.0/8, 169.254.0.0/16, 224.0.0.0/4, 255.255.255.255/32 } return
        meta nfproto ipv6 ip6 daddr { ::1/128, fe80::/10, ff00::/8 } return
        meta mark 0x00002025 counter ct mark set 0x00002024 return
        socket cgroupv2 level 5 @throne_cgroups counter meta mark set 0x00002025 ct mark set 0x00002024
      }
      chain output_transport {
        type route hook output priority mangle + 3; policy accept;
        meta skuid 0 ct mark 0x00002024 meta mark & 0x00ff0000 != 0x00080000 udp sport ${toString config.services.tailscale.port} counter meta mark set 0x00080000
      }
      chain output_to_tun {
        type route hook output priority mangle + 4; policy accept;
        oifname "lo" return
        oifname "throne-tun" return
        fib daddr type local return
        meta mark 0x00002024 return
        meta mark 0x00002025 return
        ct mark 0x00002024 return
        meta mark 0x00002023 return
        meta mark & 0x00ff0000 == 0x00080000 return
        socket cgroupv2 level 5 @vm_cgroups return
        socket cgroupv2 level 5 @throne_cgroups return
        meta nfproto ipv4 ip daddr { 127.0.0.0/8, 169.254.0.0/16, 224.0.0.0/4, 255.255.255.255/32 } return
        meta nfproto ipv6 ip6 daddr { ::1/128, fe80::/10, ff00::/8 } return
        counter meta mark set 0x00002023
      }
      chain prerouting_to_tun {
        type filter hook prerouting priority mangle + 4; policy accept;
        iifname != { "virbr0", "docker0" } return
        fib daddr type local return
        meta mark 0x00002024 return
        meta mark 0x00002025 return
        ct mark 0x00002024 return
        meta mark 0x00002023 return
        meta nfproto ipv4 ip daddr { 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 224.0.0.0/4, 255.255.255.255/32 } return
        meta nfproto ipv6 ip6 daddr { ::1/128, fd7a:115c:a1e0::/48, fe80::/10, ff00::/8 } return
        counter meta mark set 0x00002023
      }
      chain vm_killswitch {
        type filter hook output priority filter; policy accept;
        socket cgroupv2 level 5 @vm_cgroups oifname != { "lo", "${config.services.tailscale.interfaceName}" } counter reject with icmpx admin-prohibited
      }
      chain postrouting_phys {
        type filter hook postrouting priority mangle; policy accept;
        oifname { "wlp0s20f3", "eno1" } ct direction original ct mark 0x00000000 counter ct mark set 0x00004000
      }
      chain postrouting_nat {
        type nat hook postrouting priority srcnat; policy accept;
        meta mark 0x00002025 oifname { "wlp0s20f3", "eno1" } masquerade
      }
    '';
  };
  systemd.services.throne-tailscale-rules = let
    # Route Windows guest traffic through main before the Tailscale rule at 5270.
    win11WifiRule = "pref 5260 iif virbr-win11 from 192.168.123.0/24 lookup main";
    bpfPinDir = "/sys/fs/bpf/ts-priority";
  in {
    description = "Policy routing rules for Throne TUN and Tailscale coexistence";
    after = ["network-pre.target"];
    wantedBy = ["multi-user.target"];
    path = [pkgs.bpftools pkgs.coreutils pkgs.iproute2];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      for family in -4 -6; do
        for pref in 5200 5201 5202 5204 5205; do
          while ip "$family" rule del pref "$pref" 2>/dev/null; do :; done
        done
        ip "$family" rule add pref 5200 fwmark 0x2025 lookup main
        ip "$family" rule add pref 5201 fwmark 0x2025 unreachable
        ip "$family" rule add pref 5202 fwmark 0x2023 dport 53 goto 5205
        ip "$family" rule add pref 5204 fwmark 0x2023 lookup main suppress_prefixlength 0
        ip "$family" rule add pref 5205 fwmark 0x2023 lookup 2022
      done
      while ip -4 rule del ${win11WifiRule} 2>/dev/null; do :; done
      ip -4 rule add ${win11WifiRule}

      bpftool cgroup detach /sys/fs/cgroup cgroup_inet4_connect pinned ${bpfPinDir}/ts_connect4 2>/dev/null || true
      bpftool cgroup detach /sys/fs/cgroup cgroup_inet6_connect pinned ${bpfPinDir}/ts_connect6 2>/dev/null || true
      rm -rf ${bpfPinDir}
      bpftool prog loadall ${tsPriorityBpf}/ts-priority-bpf.o ${bpfPinDir} pinmaps ${bpfPinDir}
      bpftool cgroup attach /sys/fs/cgroup cgroup_inet4_connect pinned ${bpfPinDir}/ts_connect4 multi
      bpftool cgroup attach /sys/fs/cgroup cgroup_inet6_connect pinned ${bpfPinDir}/ts_connect6 multi
    '';
    preStop = ''
      bpftool cgroup detach /sys/fs/cgroup cgroup_inet4_connect pinned ${bpfPinDir}/ts_connect4 2>/dev/null || true
      bpftool cgroup detach /sys/fs/cgroup cgroup_inet6_connect pinned ${bpfPinDir}/ts_connect6 2>/dev/null || true
      rm -rf ${bpfPinDir}
      while ip -4 rule del ${win11WifiRule} 2>/dev/null; do :; done
      for family in -4 -6; do
        for pref in 5200 5201 5202 5204 5205; do
          while ip "$family" rule del pref "$pref" 2>/dev/null; do :; done
        done
      done
    '';
  };
  systemd.services.vm-cgroup-nft-sync = {
    description = "Sync VM and Throne cgroups into nftables ts-priority sets";
    after = ["nftables.service" "throne-tailscale-rules.service"];
    requires = ["nftables.service"];
    partOf = ["nftables.service"];
    wantedBy = ["multi-user.target"];
    path = [pkgs.bpftools pkgs.nftables];
    serviceConfig = {
      Type = "simple";
      Restart = "always";
      RestartSec = "1s";
      ExecStart = lib.escapeShellArgs [
        "${pkgs.python3}/bin/python3"
        "${repoRoot + "/Program Files/Scripts/vm-cgroup-nft-sync.py"}"
        "--extra-set"
        "throne_cgroups=^app-[Tt]hrone(@|-).*\\.(service|scope)$"
        "--bpf-map"
        "/sys/fs/bpf/ts-priority/cgroup_marks"
        "--bpf-set"
        "vm_cgroups=0x2024"
        "--bpf-set"
        "throne_cgroups=0x2025"
      ];
    };
  };
  systemd.services.tailscale-priority = {
    description = "Route Tailscale traffic directly, bypassing Throne TUN";
    after = ["tailscaled.service"];
    bindsTo = ["tailscaled.service"];
    partOf = ["tailscaled.service"];
    wantedBy = ["tailscaled.service"];
    path = [pkgs.iproute2 pkgs.coreutils];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      for _ in $(seq 1 25); do
        ip link show dev ${config.services.tailscale.interfaceName} >/dev/null 2>&1 && break
        sleep 0.2
      done
      if ip link show dev ${config.services.tailscale.interfaceName} >/dev/null 2>&1; then
        ip -4 route replace 100.64.0.0/10 dev ${config.services.tailscale.interfaceName} proto static metric 1000
        ip -6 route replace fd7a:115c:a1e0::/48 dev ${config.services.tailscale.interfaceName} proto static metric 1000 || true
      fi
    '';
  };
}
