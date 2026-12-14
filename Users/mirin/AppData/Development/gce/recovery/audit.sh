#!/usr/bin/env bash
set -euo pipefail
single_unit(){
  local active=() unit
  for unit in "$@"; do
    if systemctl --user is-active --quiet "$unit"; then active+=("$unit"); fi
  done
  if (( ${#active[@]} != 1 )); then echo "Expected one active unit among $*" >&2; return 1; fi
  unit=${active[0]}
  systemctl --user is-enabled --quiet "$unit" || return 1
  if [[ "$unit" == *.timer ]]; then
    test "$(systemctl --user show --value -p Result "${unit%.timer}.service")" = success
  fi
  echo "$unit"
}
endpoint(){
  local port=$1 path=$2 unit=$3 lines pid
  lines=$(ss -Hltnp "sport = :$port")
  pid=$(systemctl --user show "$unit" -p MainPID --value)
  [[ "$lines" != *$'\n'* && "$lines" == *"127.0.0.1:$port "* && "$lines" == *"pid=$pid,"* ]]
  curl --noproxy '*' -fsS --max-time 25 --retry 3 --retry-connrefused "http://127.0.0.1:$port${path}/nix-cache-info" | grep -Fxq 'StoreDir: /nix/store'
  echo "$unit pid=$pid 127.0.0.1:$port OK"
}
drive=$(single_unit gce-cache.service)
attic=$(single_unit cef-attic.service gce-attic.service)
endpoint 17891 "" "$drive"
endpoint 17892 /forge "$attic"
single_unit cef-board-control.timer cef-web-control.timer
single_unit cef-board-sync.timer cef-board-publish.timer
single_unit cef-8078-snapshot.timer cef-cache-snapshot.timer
