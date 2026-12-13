# rins配置维护指南

从仓库根目录运行下列命令。系统入口是[System32](../Windows/System32/default.nix)，用户入口是[AppData](../Users/mirin/AppData/default.nix)。新增模块时，在所属入口显式导入。Flake只会读取Git已跟踪的文件，新文件可先用`git add -N -- "路径"`纳入求值。

## 按任务找配置

| 任务 | 从这里开始 | 关联文件和注意事项 |
| --- | --- | --- |
| 改主题颜色、明暗模式 | [configuration.nix](../Windows/System32/configuration.nix) | [windows-modern.nix](../Windows/System32/windows-modern.nix)负责打包、补丁和会话服务。修改同步逻辑前，检查[apply.nix](../Windows/System32/windows-modern/apply.nix)中的配置哈希和首次应用分支。 |
| 改主题备份范围 | [backup.py](../Windows/System32/windows-modern/backup.py) | [restore.py](../Windows/System32/windows-modern/restore.py)读取已有清单。测试时使用临时目录，避免覆盖桌面设置。 |
| 改字体回退 | [typography.conf](../Windows/System32/windows-modern/typography.conf) | 主题字体规则仅在启用对应资源时安装。系统字体在[Windows/Fonts](../Windows/Fonts/default.nix)。 |
| 调整内存策略 | [memory.nix](../Windows/System32/memory.nix) | [nohang.conf](../Windows/System32/nohang.conf)定义进程优先级和阈值。Baloo的独立内存限制在[services.nix](../Windows/System32/services.nix)。 |
| 改代理、出口和虚拟机隔离 | [network-routing.nix](../Program%20Files/Services/network-routing.nix) | [Throne](../Program%20Files/Services/throne.nix)负责启动器，[Tailscale](../Program%20Files/Services/tailscale.nix)负责包和防火墙，[NTP](../Program%20Files/Services/ntp-wifi.nix)负责Wi-Fi路由。跨服务的标记和规则优先级集中在入口。 |
| 改应用和启动项 | [Applications.nix](../Users/mirin/AppData/Applications.nix) | 系统级Flatpak仓库、重试和权限在[flatpak.nix](../Windows/System32/flatpak.nix)。翻译参数在[tsuyaku.toml](../Users/mirin/AppData/Media/tsuyaku.toml)，不要写入密钥。 |
| 改终端字体、颜色和快捷键 | [emulators.nix](../Users/mirin/AppData/Terminal/emulators.nix) | Kitty和Ghostty共用调色板。Zsh、提示符和别名在[shell.nix](../Users/mirin/AppData/Terminal/shell.nix)，分屏和窗口标题在[tmux.nix](../Users/mirin/AppData/Terminal/tmux.nix)。 |
| 改云盘挂载点或配额 | [cloud-drives.nix](../Users/mirin/AppData/cloud-drives.nix) | `drives`定义各盘，`cacheGB`定义共享缓存镜像大小。[挂载脚本](../Users/mirin/AppData/cloud-mount-scripts.nix)会拒绝大小不符的旧镜像。改容量前须另行安排迁移并核实待上传数据。 |

## 验证改动

只改一侧时，构建对应的目标即可。下列命令都不会激活配置。

```sh
nix build .#nixosConfigurations.rins.config.system.build.toplevel --no-link
nix build .#homeConfigurations.mirin.activationPackage --no-link
nix build .#checks.x86_64-linux.configuration-tests --no-link -L
nix flake check
```

[配置回归测试](../Program%20Files/Scripts/configuration-tests.nix)检查Tailscale服务的启动顺序，运行虚拟机控制组测试，检查主题脚本语法，并在构建沙箱中验证主题备份恢复和云盘挂载点保护。测试不接入真实云盘，也不修改当前桌面。

重构前后可以比较两侧的`drvPath`。系统的Nix registry包含当前仓库，单独改文档也可能改变系统构建标识。此时应继续比较生成的服务、脚本和包，确认差异来自哪些输入。

## 先看运行状态

```sh
systemctl --failed
systemctl --user --failed
journalctl -b -u flatpak-managed-install.service --no-pager -n 20
balooctl6 status
systemctl --user show kde-baloo.service -p MemoryCurrent -p MemoryHigh -p MemoryMax -p MemorySwapCurrent
group=$(systemctl --user show kde-baloo.service -p ControlGroup --value)
if [ -n "$group" ]; then
  cat "/sys/fs/cgroup$group/memory.pressure" "/sys/fs/cgroup$group/memory.events"
fi
cat /proc/pressure/memory
```

遇到索引卡顿时，间隔一分钟比较待处理文件数、内存压力和`high`计数增量。计数会累积，单次读数无法说明当前是否仍在限流。Flatpak启动失败时，先看本次启动日志，再用`getent ahosts dl.flathub.org`检查当前解析结果。

## 验证启动耗时

在重启后的同一次会话里运行以下命令。

```sh
systemd-analyze time
systemd-analyze critical-chain graphical.target
systemd-analyze --user critical-chain graphical-session.target
journalctl -b -o short-monotonic -u NetworkManager-wait-online -u tailscaled -u tailscale-loopback -u tailscale-priority
```

`tailscale-loopback.service`在守护进程就绪后等待`ts-input`，再让本机路由和操作员设置继续。查看关键路径时，确认图形目标无需等这段轮询。云盘服务由用户计时器异步启动，`systemd-analyze --user blame`列出的耗时不能直接计入登录时间。
