{
  config,
  lib,
  pkgs,
  ...
}: let
  expSkill = ".gemini/config/skills/exp";
  codex = lib.escapeShellArg "${config.home.profileDirectory}/bin/codex";
  gptWorker = pkgs.writeShellScript "exp-gpt-worker" ''
    set -euo pipefail
    export PATH=${lib.makeBinPath [pkgs.coreutils]}:$PATH
    usage() {
      echo "Usage: gpt-worker [-r] [-m MODEL] [-e EFFORT] [-d RUN_DIR] WORKSPACE BRIEF_FILE" >&2
      exit 2
    }
    model=gpt-6.2-sol
    effort=medium
    run_dir=
    readonly_mode=0
    while getopts ':rm:e:d:h' opt; do
      case $opt in
        r) readonly_mode=1 ;;
        m) model=$OPTARG ;;
        e) effort=$OPTARG ;;
        d) run_dir=$OPTARG ;;
        *) usage ;;
      esac
    done
    shift $((OPTIND - 1))
    [[ $# -eq 2 ]] || usage
    workspace=$1
    brief=$2
    if [[ $model =~ ^gpt-[0-9]+(\.[0-9]+)*-sol$ ]]; then
      :
    elif [[ $model =~ ^gpt-[0-9]+(\.[0-9]+)*-astra$ ]]; then
      if [[ $readonly_mode -ne 1 ]]; then
        echo "GPT Astra models require read-only mode (-r)." >&2
        exit 2
      fi
    else
      echo "MODEL must be a GPT Sol or Astra model (gpt-<version>-sol or gpt-<version>-astra)." >&2
      exit 2
    fi
    case $effort in
      low | medium | high | xhigh | max | ultra) ;;
      *)
        echo "EFFORT must be one of: low medium high xhigh max ultra." >&2
        exit 2
        ;;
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
    if [[ $readonly_mode -eq 1 ]]; then
      mode=read-only+net
      sandbox_args=(
        -c 'default_permissions="audit"'
        -c 'permissions.audit.extends=":read-only"'
        -c 'permissions.audit.network.enabled=true'
        -c 'web_search="live"'
      )
    else
      mode=workspace-write
      sandbox_args=(-s workspace-write)
    fi
    echo "model=$model effort=$effort mode=$mode workspace=$workspace"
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
    mcpServers.nixos = {
      command = "${pkgs.mcp-nixos}/bin/mcp-nixos";
    };
  };
in {
  # Keep the mcp-nixos store path updated across rebuilds while leaving
  # ~/.gemini/config/mcp_config.json mutable for `agy mcp` and Antigravity UI.
  home.activation.antigravityMcpConfig = lib.hm.dag.entryAfter ["linkGeneration"] (
    lib.hm.generators.mkImpureConfigMerger {
      inherit pkgs;
      format = "json";
      empty = "{}";
      jqOperation = "({ mcpServers: { nixos: { disabled: false } } } * $dynamic * $static)";
      path = "${config.home.homeDirectory}/.gemini/config/mcp_config.json";
      staticSettings = staticMcpConfig;
    }
  );

  home.file = {
    "${expSkill}/SKILL.md".source = ./exp/SKILL.md;
    "${expSkill}/gpt-worker".source = gptWorker;
  };

  home.packages = [
    pkgs.mcp-nixos
  ];
}
