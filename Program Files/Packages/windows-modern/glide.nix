{
  stdenv,
  cmake,
  ninja,
  pkg-config,
  jq,
  kdePackages,
  wayland,
  libepoxy,
  libdrm,
  vulkan-headers,
  vulkan-loader,
  libxcb,
}:
stdenv.mkDerivation {
  pname = "windows-modern-glide";
  inherit (kdePackages.kwin) version src;
  sourceRoot = "kwin-${kdePackages.kwin.version}/src/plugins/glide";

  nativeBuildInputs = [cmake ninja pkg-config jq kdePackages.extra-cmake-modules kdePackages.qttools];
  buildInputs = [
    kdePackages.kwin
    kdePackages.kdecoration
    kdePackages.kconfig
    kdePackages.kcoreaddons
    kdePackages.kwindowsystem
    kdePackages.qtbase
    kdePackages.qtdeclarative
    wayland
    libepoxy
    libdrm
    vulkan-headers
    vulkan-loader
    libxcb
  ];
  dontWrapQtApps = true;

  postPatch = ''
    substituteInPlace glide.cpp \
      --replace-fail 'animation.timeLine.setDuration(m_duration);
        animation.timeLine.setEasingCurve(QEasingCurve::OutCurve);' \
        'animation.timeLine.setDuration(m_duration * 2);
        animation.timeLine.setEasingCurve(QEasingCurve::OutCurve);'
    jq '.KPlugin.Id = "windows-modern-glide"
        | .KPlugin.Name += " (Windows Modern)"
        | del(."X-KDE-ConfigModule")' metadata.json > metadata.json.stripped

    cat > CMakeLists.txt <<'CMAKE'
    cmake_minimum_required(VERSION 3.24)
    project(windows-modern-glide LANGUAGES CXX)
    set(CMAKE_CXX_STANDARD 20)
    set(CMAKE_AUTOMOC ON)
    set(CMAKE_INCLUDE_CURRENT_DIR ON)
    list(APPEND CMAKE_AUTOMOC_MACRO_NAMES KWIN_EFFECT_FACTORY_SUPPORTED)

    find_package(ECM 6.0.0 REQUIRED NO_MODULE)
    list(APPEND CMAKE_MODULE_PATH ''${ECM_MODULE_PATH})
    include(KDEInstallDirs)
    include(KDECMakeSettings)
    find_package(Qt6 REQUIRED COMPONENTS Core Gui Widgets DBus Qml Quick)
    find_package(KF6 REQUIRED COMPONENTS Config CoreAddons WindowSystem)
    find_package(KWin REQUIRED)

    set(glide_sources glide.cpp glide.h main.cpp)
    kconfig_add_kcfg_files(glide_sources glideconfig.kcfgc)

    kcoreaddons_add_plugin(windows-modern-glide
        SOURCES ''${glide_sources}
        INSTALL_NAMESPACE "kwin/effects/plugins"
    )
    target_link_libraries(windows-modern-glide PRIVATE KWin::kwin KF6::ConfigGui KF6::CoreAddons)
    CMAKE
  '';
}
