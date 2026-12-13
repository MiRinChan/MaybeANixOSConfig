{pkgs, ...}: let
  ntpWifiRoutes = pkgs.writeShellScript "ntp-wifi-routes" ''
    set -euo pipefail
    exec 9>/run/lock/ntp-wifi-routes.lock
    ${pkgs.util-linux}/bin/flock 9
    ip=${pkgs.iproute2}/bin/ip
    for family in -4 -6; do
      "$ip" "$family" route replace unreachable default table 123 metric 42760
      "$ip" "$family" route flush table 123 dev wlp0s20f3
      routes=$("$ip" "$family" route show table main dev wlp0s20f3 2>/dev/null || true)
      # Copy connected routes before their default gateway.
      for kind in connected default; do
        while read -r -a route; do
          [ "''${#route[@]}" -gt 0 ] || continue
          if [ "''${route[0]}" = default ]; then
            [ "$kind" = default ] || continue
          else
            [ "$kind" = connected ] || continue
          fi
          "$ip" "$family" route replace table 123 "''${route[@]}" dev wlp0s20f3
        done <<< "$routes"
      done
      while "$ip" "$family" rule del pref 5101 ipproto udp dport 123 table 123 2>/dev/null; do :; done
      "$ip" "$family" rule add pref 5101 ipproto udp dport 123 table 123
    done
  '';
in {
  # NTP clients use Wi-Fi. Table 123 rejects traffic while Wi-Fi has no route.
  networking.networkmanager.dispatcherScripts = [
    {
      type = "basic";
      source = pkgs.writeShellScript "ntp-wifi-dispatcher" ''
        [ "''${1:-}" = wlp0s20f3 ] || exit 0
        ${ntpWifiRoutes}
      '';
    }
  ];
  systemd.services.ntp-wifi-direct = {
    description = "Route NTP clients through Wi-Fi";
    after = ["network.target" "nftables.service"];
    before = ["chronyd.service"];
    wantedBy = ["multi-user.target"];
    path = [pkgs.iproute2];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = "${ntpWifiRoutes}";
    preStop = ''
      for family in -4 -6; do
        while ip "$family" rule del pref 5101 ipproto udp dport 123 table 123 2>/dev/null; do :; done
        ip "$family" route flush table 123
      done
    '';
  };
  networking.nftables.tables.ntp_wifi_direct = {
    family = "inet";
    content = ''
      chain output {
        type route hook output priority mangle - 3; policy accept;
        udp dport 123 counter meta mark set 0x2024 ct mark set 0x2024
      }
    '';
  };
  systemd.services.chronyd = {
    requires = ["ntp-wifi-direct.service"];
    after = ["ntp-wifi-direct.service"];
  };
}
