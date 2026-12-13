export CCACHE_DIR=/home/builder/ccache CCACHE_MAXSIZE=100Gi CCACHE_BASEDIR=/home/builder/work CCACHE_COMPILERCHECK=content CEF_USE_GN=1
export GN_OUT_CONFIGS=Release_GN_x64
export GN_DEFINES='is_official_build=true chrome_pgo_phase=0 symbol_level=0 cc_wrapper="ccache" use_remoteexec=false'
export DEPOT_TOOLS_METRICS=0

export LANG=C.UTF-8
unset LC_ALL LC_CTYPE LC_MESSAGES
