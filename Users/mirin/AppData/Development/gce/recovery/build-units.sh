#!/usr/bin/env bash
set -euo pipefail
cd "$HOME/nixos-config"
mkdir -p "$HOME/.forge/recovery"
nix build --builders '' --max-jobs 1 --out-link ~/.forge/recovery/hm-units --impure --expr '
let
 f=builtins.getFlake (builtins.getEnv "HOME"+"/nixos-config");
 hm=f.homeConfigurations.mirin;
 files=hm.config.xdg.configFile;
 names=["forge-candidates" "forge-cef-watch" "cef-web-control" "cef-board-publish" "cef-cache-snapshot"];
 units=["gce-cache.service" "gce-attic.service"] ++ builtins.concatMap (n: [ (n+".timer") (n+".service") ]) names;
in hm.pkgs.linkFarm "forge-user-units" (map (name: { inherit name; path=(builtins.getAttr ("systemd/user/"+name) files).source; }) units)'
