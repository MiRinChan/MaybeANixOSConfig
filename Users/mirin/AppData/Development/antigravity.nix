{
  config,
  lib,
  pkgs,
  ...
}: let
  expSkill = ".gemini/config/skills/exp";
  computerUseSkill = ".gemini/config/skills/computer-use";
  computerUsePython = pkgs.python3.withPackages (ps: [ps.pillow]);
  computerUseMcp = pkgs.writeShellApplication {
    name = "computer-use-mcp";
    runtimeInputs = [
      computerUsePython
      pkgs.dotool
      pkgs.kdotool
      pkgs.wl-clipboard
    ];
    text = ''
      export PATH="$PATH:/run/current-system/sw/bin"
      exec ${computerUsePython}/bin/python3 ${./computer-use/server.py} "$@"
    '';
  };
  codex = lib.escapeShellArg "${config.home.profileDirectory}/bin/codex";
  gptWorker = pkgs.writeShellScript "exp-gpt-worker" ''
    set -euo pipefail
    export PATH=${lib.makeBinPath [pkgs.coreutils]}:$PATH
    usage() {
      echo "Usage: gpt-worker [-x | -r] [-d RUN_DIR] WORKSPACE BRIEF_FILE" >&2
      echo "Default: implement (low). -x: explore (medium). -r: review (high)." >&2
      exit 2
    }
    model=gpt-6.3-astra
    role=implement
    run_dir=
    while getopts ':xrd:h' opt; do
      case $opt in
        x | r)
          [[ $role == implement ]] || usage
          if [[ $opt == x ]]; then
            role=explore
          else
            role=review
          fi
          ;;
        d) run_dir=$OPTARG ;;
        *) usage ;;
      esac
    done
    shift $((OPTIND - 1))
    [[ $# -eq 2 ]] || usage
    workspace=$1
    brief=$2
    case $role in
      implement) effort=low ;;
      explore) effort=medium ;;
      review) effort=high ;;
    esac
    if [[ $workspace != /* || ! -d $workspace ]]; then
      echo "WORKSPACE must be an absolute directory." >&2
      exit 2
    fi
    if [[ ! -f $brief || ! -r $brief || ! -s $brief ]]; then
      echo "BRIEF_FILE must be a readable, non-empty file." >&2
      exit 2
    fi
    if [[ -z $run_dir ]]; then
      run_dir="''${XDG_STATE_HOME:-$HOME/.local/state}/exp/runs/$(date +%Y%m%dT%H%M%S)-$$"
    fi
    mkdir -p -- "$run_dir"
    report=$run_dir/report.md
    log=$run_dir/log.txt
    # Grant writes only to the workspace, without the default temporary roots.
    mode=workspace-only
    sandbox_args=(
      -c 'default_permissions="exp"'
      -c 'permissions.exp.extends=":read-only"'
      -c 'permissions.exp.filesystem.:workspace_roots="write"'
    )
    if [[ $role != implement ]]; then
      mode=workspace-only+net
      sandbox_args+=(
        -c 'permissions.exp.network.enabled=true'
        -c 'web_search="live"'
      )
    fi
    echo "role=$role model=$model effort=$effort mode=$mode workspace=$workspace"
    echo "log: $log"

    cd -- "$workspace"
    unset OPENAI_API_KEY CODEX_API_KEY OPENAI_BASE_URL
    status=0
    ${codex} -c 'forced_login_method="chatgpt"' -c "model_reasoning_effort=\"$effort\"" -a never exec \
      --ignore-user-config --ephemeral --skip-git-repo-check "''${sandbox_args[@]}" \
      -m "$model" -o "$report" - <"$brief" >"$log" 2>&1 || status=$?

    echo "exit: $status"
    if [[ -s $report ]]; then
      echo "report: $report"
      echo "----"
      cat -- "$report"
    else
      echo "No report written; last log lines:"
      tail -n 40 -- "$log"
    fi
    exit "$status"
  '';
  jsonFormat = pkgs.formats.json {};
  staticMcpConfig = jsonFormat.generate "antigravity-mcp-config.json" {
    mcpServers = {
      nixos = {
        command = "${pkgs.mcp-nixos}/bin/mcp-nixos";
      };
      "computer-use" = {
        command = "${computerUseMcp}/bin/computer-use-mcp";
      };
    };
  };
in {
  # Keep managed MCP store paths updated across rebuilds while leaving
  # ~/.gemini/config/mcp_config.json mutable for `agy mcp` and Antigravity UI.
  home.activation.antigravityMcpConfig = lib.hm.dag.entryAfter ["linkGeneration"] (
    lib.hm.generators.mkImpureConfigMerger {
      inherit pkgs;
      format = "json";
      empty = "{}";
      jqOperation = "({ mcpServers: { nixos: { disabled: false }, \"computer-use\": { disabled: false } } } * $dynamic * $static)";
      path = "${config.home.homeDirectory}/.gemini/config/mcp_config.json";
      staticSettings = staticMcpConfig;
    }
  );

  home.file = {
    "${expSkill}/SKILL.md".source = ./exp/SKILL.md;
    "${expSkill}/gpt-worker".source = gptWorker;
    "${computerUseSkill}/SKILL.md".source = ./computer-use/SKILL.md;
  };

  home.packages = [
    computerUseMcp
    pkgs.dotool
    pkgs.kdotool
    pkgs.mcp-nixos
    pkgs.wl-clipboard
  ];
}
