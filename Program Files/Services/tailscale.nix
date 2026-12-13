{
  config,
  lib,
  pkgs,
  ...
}: {
  services.tailscale = {
    enable = true;
    # Use the upstream release until nixpkgs includes hybrid ML-KEM handshakes.
    package = let
      version = "1.106.3";
      archive = pkgs.fetchurl {
        url = "https://pkgs.tailscale.com/stable/tailscale_${version}_amd64.tgz";
        hash = "sha256-rFRIpFSYjSRjrKRna6kKkw1MgQFpwf1pHCDARmkkNeI=";
      };
    in
      pkgs.runCommand "tailscale-${version}" {
        inherit version;
        meta.mainProgram = "tailscale";
        nativeBuildInputs = [pkgs.makeWrapper];
      } ''
        tar -xzf ${archive} --strip-components=1
        install -Dm755 tailscale "$out/bin/tailscale"
        install -Dm755 tailscaled "$out/bin/tailscaled"
        ln -s ${pkgs.tailscale}/bin/get-authkey "$out/bin/get-authkey"
        wrapProgram "$out/bin/tailscaled" \
          --prefix PATH : ${lib.makeBinPath [pkgs.getent pkgs.iproute2 pkgs.iptables pkgs.shadow]} \
          --suffix PATH : ${lib.makeBinPath [pkgs.procps]}
        sed -i -e "s#/usr/sbin#$out/bin#" -e '/^EnvironmentFile=/d' systemd/tailscaled.service
        substituteInPlace systemd/tailscale-wait-online.service --replace-fail /usr/bin "$out/bin"
        install -Dm444 -t "$out/lib/systemd/system" systemd/{tailscaled.service,tailscale-online.target,tailscale-wait-online.service}
      '';
    extraSetFlags = ["--operator=mirin"];
  };
  networking.firewall = {
    enable = true;
    # Always allow traffic from your Tailscale network
    trustedInterfaces = [config.services.tailscale.interfaceName];
    # Allow the Tailscale UDP port through the firewall
    allowedUDPPorts = [config.services.tailscale.port];
    # Exit routing can send unmarked discovery replies through tailscale0, and
    # physical NIC replies for ThroneCore/NTP/Win11 arrive with mark 0 while
    # table 52 routes public destinations to tailscale0.
    extraReversePathFilterRules = ''
      udp dport ${toString config.services.tailscale.port} accept
      iifname "wlp0s20f3" udp sport 123 ct state established,related ct direction reply accept
      iifname { "wlp0s20f3", "eno1" } ct state established,related ct direction reply ct mark { 0x00002024, 0x00004000 } accept
    '';
  };

  # ts-input can appear several seconds after the daemon signals readiness.
  # Keep the probe ahead of our routing and operator setup, off the boot path.
  systemd.services.tailscale-loopback = {
    description = "Allow loopback traffic from the Tailscale address range";
    wantedBy = ["tailscaled.service"];
    after = ["tailscaled.service"];
    before = ["tailscale-priority.service" "tailscaled-set.service"];
    bindsTo = ["tailscaled.service"];
    partOf = ["tailscaled.service"];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      for i in $(${pkgs.coreutils}/bin/seq 1 30); do
        if ${pkgs.iptables}/bin/iptables -S ts-input >/dev/null 2>&1; then
          ${pkgs.iptables}/bin/iptables -C ts-input -i lo -s 100.64.0.0/10 -j ACCEPT 2>/dev/null || \
          ${pkgs.iptables}/bin/iptables -I ts-input 1 -i lo -s 100.64.0.0/10 -j ACCEPT || true
          exit 0
        fi
        ${pkgs.coreutils}/bin/sleep 0.2
      done
      exit 0
    '';
  };
}
