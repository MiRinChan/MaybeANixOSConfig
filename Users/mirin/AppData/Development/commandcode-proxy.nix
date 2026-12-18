{
  config,
  pkgs,
  ...
}: let
  rev = "fecbba393e7d7bdc23e9df1ddc982e53e4ad8f16";
  source = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/MAXeaglet/commandcode-proxy/${rev}/proxy.mjs";
    hash = "sha256-CiJwkjM4YLtxAVBiFJwDR2MT0oXP6BiJKTI/vrohSTg=";
  };
  node = "${pkgs.nodejs_22}/bin/node";
  proxy = pkgs.runCommand "commandcode-proxy.mjs" {nativeBuildInputs = [pkgs.patch];} ''
    patch --fuzz=0 -o "$out" "${source}" < ${./commandcode-proxy.patch}
    ${node} --check "$out"
    sed '/^const server = http.createServer/,$d' "$out" > test.mjs
    cat ${./commandcode-proxy.test.mjs} >> test.mjs
    ${node} test.mjs
  '';
  image = pkgs.dockerTools.buildLayeredImage {
    name = "commandcode-proxy";
    config = {
      Cmd = [node "${proxy}"];
      # Long FX compactions can pause before the first upstream token.
      Env = ["CC_MAX_INFLIGHT=4" "CC_STREAM_IDLE_MS=180000"];
      User = "1000:1000";
    };
  };
  docker = "${pkgs.docker}/bin/docker";
  start = pkgs.writeShellScript "commandcode-start" ''
    set -eu
    dir="$RUNTIME_DIRECTORY"
    # Only the socket directory is writable by the mapped container UID.
    ${pkgs.coreutils}/bin/install -d -m 0777 "$dir/inbound"
    NODE_EXTRA_CA_CERTS=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt \
      ${node} ${./commandcode-bridge.mjs} &
    bridge=$!
    trap 'kill "$bridge" 2>/dev/null || true' EXIT
    for ((i=0; i<100; i++)); do
      kill -0 "$bridge"
      if [[ -S "$dir/upstream.sock" ]]; then break; fi
      ${pkgs.coreutils}/bin/sleep 0.05
    done
    [[ -S "$dir/upstream.sock" ]]
    ${docker} run --rm --name commandcode-proxy --pull=never \
      --network=none --read-only --cap-drop=ALL --security-opt=no-new-privileges \
      --memory=2g --memory-swap=2g --cpus=2 --pids-limit=64 \
      --mount "type=bind,src=$dir/inbound,dst=/inbound" \
      --mount "type=bind,src=$dir/upstream.sock,dst=/upstream.sock,readonly" \
      commandcode-proxy:${image.imageTag} &
    wait -n "$bridge" "$!"
  '';
  key = config.sops.secrets."commandcode/api-key".path;
in {
  systemd.user.services.commandcode-proxy = {
    Unit = {
      Description = "Command Code API proxy";
      Requires = ["docker.service"];
      Wants = ["sops-nix.service"];
      After = ["docker.service" "sops-nix.service"];
    };
    Service = {
      Environment = [
        "DOCKER_HOST=unix://%t/docker.sock"
        "COMMANDCODE_KEY_FILE=${key}"
      ];
      ExecStartPre = "${docker} load --input ${image}";
      RuntimeDirectory = "commandcode-proxy";
      RuntimeDirectoryMode = "0700";
      ExecStart = "${start}";
      ExecStop = "${docker} stop commandcode-proxy";
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = ["default.target"];
  };
}
