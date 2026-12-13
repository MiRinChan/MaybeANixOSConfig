# 在这台电脑上维护Nix配置

这个仓库同时管理`rins`的NixOS系统和`mirin`的独立Home Manager环境。两者共用[flake.nix](flake.nix)和[flake.lock](flake.lock)，分别构建、分别激活。系统切换不会激活用户配置。

## 开始工作

1. 在仓库根目录运行`git status --short --branch`和`git diff --cached --stat`。只查看与任务有关的差异。其他会话可能正在修改同一文件，写入前重新核对目标片段，保留无关改动和现有暂存区。
2. 从下表选择入口，沿`imports`和`callPackage`找到实际定义。先读目标模块、它引用的脚本和对应测试。查询上游选项或软件包时优先使用`mcp-nixos`，再用本仓库锁定的输入和overlay核实。
3. 排查运行故障时，先记录可复测的现象。系统服务用`systemctl`和`journalctl -b`，用户服务加`--user`。区分工作树、已构建产物和当前运行版本。磁盘清理前先测`df -h / /home /nix /boot`，核实用途和授权范围。

## 去哪里改

| 任务 | 入口 | 判断依据 |
| --- | --- | --- |
| 系统启动、硬件、网络、内存、桌面 | [Windows/System32/default.nix](Windows/System32/default.nix) | 从这里追踪主机模块、字体、显卡驱动和系统应用。 |
| 系统软件和后台服务 | [Program Files/default.nix](Program%20Files/default.nix) | 面向整台机器的程序放在`Applications/`，常驻服务和网络策略放在`Services/`。 |
| 用户软件、终端和开发工具 | [Users/mirin/home.nix](Users/mirin/home.nix) → [AppData/default.nix](Users/mirin/AppData/default.nix) | 先看用户overlay和会话变量，再看各应用的设置、包装脚本及用户服务。 |
| 自定义软件包和版本选择 | [Packages/default.nix](Program%20Files/Packages/default.nix)、[Overlays/default.nix](Program%20Files/Overlays/default.nix) | 追踪最终消费者使用的包集。系统、用户和独立包输出可能选用不同版本。 |
| 跨模块故障 | [维护指南](docs/maintenance.md) | 按症状查找主题、云盘、路由和索引的相关文件及诊断命令。 |

保持单主机、单用户结构。新增模块在最近的入口显式导入。就近使用相对路径，跨顶层目录使用`repoRoot + "/Program Files/…"`。Shell命令中给含空格的路径加引号。

把经常一起修改的设置放在一起。独立脚本、原生配置和测试可以拆到旁边，保留清晰的调用入口。注释说明约束、故障原因和移除补丁的条件。避免重复维护软件清单、版本号和行数。去重前后比较实际包路径，保留有意区分的版本、包装器和安装范围。

## 变更边界

默认只改仓库并构建验证。仅在用户明确要求时切换系统、激活Home Manager、重启电脑或推送提交。本机的`rebuild`会切换系统并重启Plasma Shell，验证构建时不要用它。运行云端构建、创建计费实例、发布产物或清除个人数据前，确认这些动作在用户授权范围内。

涉及下列行为时，除非任务明确要求改变，否则保留原有行为。

- **启动和认证**　保持内核参数顺序、Lanzaboote密钥目录、Btrfs子卷、`cryptroot`的FIDO2解锁、NVIDIA开放内核模块和禁用睡眠的策略。PAM U2F仅用于`kde`、`sudo`和`login`。不要顺手重新生成硬件配置。
- **网络和虚拟机**　一起检查[主机防火墙](Windows/System32/networking.nix)和[策略路由](Program%20Files/Services/network-routing.nix)。保留运行时防火墙表、反向路径检查例外、双物理网卡、NTP专用路由和虚拟机出口限制。测试覆盖Throne TUN与Tailscale出口节点的四种开关组合。主机路由查询无法证明来宾流量已隔离。
- **存储和维护**　虚拟机共享`/nix/store`时，保留[维护保护条件](Windows/System32/services.nix)，不要手动绕过它执行GC或优化。保留[VeraCrypt服务](Program%20Files/Services/veracrypt-hhd.nix)在重配置时不中断挂载的设置。云盘异常时先检查挂载点、缓存和待上传文件，避免覆盖本地文件或重建缓存镜像。
- **桌面和音频**　保持Plasma 6、SDDM Wayland和现有PipeWire、WirePlumber、JACK及USB DAC配置。主题备份和恢复用临时目录验证。不要直接改写用户的KDE配置、清空索引或引入桌面迁移模块。
- **公开接口**　从当前flake读取包、overlay和库函数。新增、删除或改名须有明确任务依据。更新依赖时限定目标输入，复核锁文件变化和本地补丁。

## 密钥与加密文件

[系统密钥声明](Windows/System32/secrets.nix)和[用户密钥声明](Users/mirin/AppData/Secrets.nix)使用不同的age身份。先确认消费者、所有者和权限。系统的`ProgramData/SOPS/system.json`封装一份二进制密钥文件，用户的`ProgramData/SOPS/mirin.yaml`按名称保存密文。

- 消费者在运行时读取`config.sops.secrets.<name>.path`。不要把明文、私钥或令牌写入Nix表达式、命令参数、日志、Git或Nix store。`.sops.yaml`只放公钥接收者及匹配规则。
- 必须处理明文时，在仓库外使用权限为`0700`的临时目录，完成加密后立即清除临时明文。不要创建空占位文件。
- 用`sops filestatus`核对加密状态，再用对应身份将解密输出重定向到`/dev/null`。检查生成服务引用的路径和权限，报告中只列文件名和验证结果。

## 如何验证

从仓库根目录运行。下面的命令不会激活配置，也不会覆盖已有的`result`链接。修改Nix文件后，先把示例路径替换为实际文件。多个文件逐个做语法检查。

```sh
file="Program Files/Services/tailscale.nix"
nix fmt -- "$file"
deadnix --fail --exclude Windows/System32/hardware-configuration.nix -- "$file"
nix-instantiate --parse "$file" >/dev/null
git diff --check
```

Git工作树中的新文件需要纳入flake求值。只对本次新增且应入库的文件使用`git add -N -- "路径"`。不要批量暂存。

| 改动 | 最低验证 |
| --- | --- |
| 仅文档 | 核对引用路径、命令和链接，运行`git diff --check`。 |
| NixOS | `nix eval .#nixosConfigurations.rins.config.system.build.toplevel.drvPath`，再运行`nix build .#nixosConfigurations.rins.config.system.build.toplevel --no-link`。 |
| Home Manager | `nix eval .#homeConfigurations.mirin.activationPackage.drvPath`，再运行`nix build .#homeConfigurations.mirin.activationPackage --no-link`。 |
| 自定义包或overlay | 构建实际受影响的包和消费者。公开包可用`nix build .#scrcpy3 --no-link`作为示例。 |
| 服务脚本、主题、云盘或路由 | 运行对应测试和`nix build .#checks.x86_64-linux.configuration-tests --no-link -L`，检查生成的服务、依赖顺序与脚本。 |
| flake输入、输出或跨模块调整 | 运行`nix flake show`和`nix flake check`。检查输出名称、`flake.lock`差异、旧路径引用和新文件是否可见。 |

[配置回归测试](Program%20Files/Scripts/configuration-tests.nix)在沙箱内检查主题脚本、备份恢复、云盘挂载点保护、虚拟机控制组和Tailscale启动顺序。它无法验证真实网络、设备、登录体验或重启耗时。遇到失败，保留具体命令和错误，区分配置错误与网络、权限、缓存或硬件阻塞。

## 提交与交付

仅提交用户要求的范围。提交前核对实际生效的`user.signingkey`、`gpg.format`和`gpg.program`，先尝试正常签名。硬件卡上的私钥可能显示为`sec>`或`ssb>`。签名失败时不要重置卡、恢复已吊销的子密钥或全局关闭签名。只有确认当前密钥无法签名且允许降级时，才对该次提交使用`--no-gpg-sign`并说明原因。

提交标题使用下列格式。软件没有语义版本时，使用锁文件或源码中可核实的短修订号。

```text
app: add|del|upgrade|downgrade|modified [software] vX.Y.Z
config: changed [description]
```

签名提交用`git verify-commit --raw HEAD`核对退出码、`GOODSIG`、`VALIDSIG`和实际指纹。区分旧子密钥的提示和本次签名的吊销或过期状态。最后检查工作树，说明本次改动、通过的检查、实际生效范围、未验证项和保留的其他工作。
