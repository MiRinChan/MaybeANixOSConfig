# 在新机器上使用Forge

## 仅获取SDK

需要Nix、同一份配置仓库和能够读取已发布产物的rclone远端`gdrive:`。通过自己的授权配置远端。无需GCP项目、签名私钥、Attic数据库、历史构建记录或控制面板。不要把主机的rclone配置发给其他人或复制到临时实例。

如果已安装新版`gce-build`，使用`tool=$(command -v gce-build)`。否则可在配置仓库单独构建工具，保留输出链接，避免切换系统。

```sh
cd "$HOME/nixos-config"
mkdir -p "$HOME/.forge"
nix build --builders '' --out-link "$HOME/.forge/cli" --impure --expr '
  let f = builtins.getFlake (builtins.getEnv "HOME" + "/nixos-config");
      pkgs = f.inputs.nixpkgs.legacyPackages.x86_64-linux;
  in builtins.head (import (f.outPath + "/Users/mirin/AppData/Development/gce/gce-build.nix") { inherit pkgs; }).home.packages'
tool="$HOME/.forge/cli/bin/gce-build"
```

固定8078构建的完整SHA-256即可跳过目录索引。相同版本号可能对应多份产物。

```sh
sha=a57d0f945ba2d6bbd858bf9436a7ed405dcf72d8f98e322be11388a4c2e16d24
CEF_ROOT=$("$tool" fetch "$sha" --branch 8078) || exit 1
export CEF_ROOT
test -s "$CEF_ROOT/Release/libcef.so"
grep CEF_VERSION "$CEF_ROOT/include/cef_version.h" | head
```

要测试从零获取，可在本目录执行`bash clean-fetch.sh "$tool"`。它创建空HOME，从Drive按构建编号重建索引，下载到临时目录，核对固定哈希、头文件、动态库、ICU、CMake和版本。退出时只清理本次测试目录。使用当前用户的rclone配置完成认证。该测试会重新下载约200MiB。

## 恢复控制机

1. 恢复配置仓库和flake.lock。恢复`~/.local/state/gce-build`时目录权限设为0700，签名私钥为0600。仅在可信控制机通过安全备份恢复签名材料、Attic配置和一致的数据库及分块快照。不要恢复旧预算、待执行命令或旧实例的SSH私钥。检查项目、账单、现有预留记录和赠金有效期。
2. 单独验证Drive的只读服务和Attic。检查公钥与系统信任配置一致。若没有原签名私钥，先使用原公钥读取历史产物，不能用同名新密钥冒充原签名。
3. 在本目录执行`bash build-units.sh`和`systemd-analyze --user verify ~/.forge/recovery/hm-units/*`。前者只构建8个用户单元，不激活整套配置。按主机维护流程部署Home Manager。网页同步还需要已配置的私有SSH目标lightsail、控制机任务状态和有效策略。新机器仅获取SDK时不用部署控制服务。
4. 执行`bash audit.sh`。它核对启用状态、每项职责只有一个活动单元、服务返回值、监听进程和缓存响应。控制与同步均为短时任务，平时应检查定时器。当前8078已完成，快照任务会跳过已完成的缓存。

| 职责 | 旧独立单元 | Home Manager单元 |
|---|---|---|
| Drive | 无 | gce-cache.service |
| Attic | cef-attic.service | gce-attic.service |
| 网页控制 | cef-board-control.timer | cef-web-control.timer |
| 仪表盘同步 | cef-board-sync.timer | cef-board-publish.timer |
| 增量快照 | cef-8078-snapshot.timer | cef-cache-snapshot.timer |

两套配置共存时，旧单元文件存在就会抑制对应的新单元。只停用旧定时器仍会阻止新定时器启动。准备迁移时先确认没有进行中的构建、上传和网页请求，验证新版单元已经部署，备份旧文件。逐项停用旧单元并移出对应的旧文件，执行`systemctl --user daemon-reload`再启动对应新单元。每一步检查运行状态，失败时先停用新单元再恢复旧文件和启用链接。旧版Home Manager安装上用于过渡的`50-forge-legacy.conf`仅重复新版定时器的启动条件，在确认新单元自带相同条件后可移出。不要删除Docker卷或缓存。

## 从中断的CEF构建恢复

E2构建进程在实例内独立运行。控制机断线时按已写入的日志字节数续读，重连前检查实例身份，原截止时间保持不变。不要再次运行构建脚本或删除输出目录。实例到期后只能用已发布的快照恢复缓存，不能恢复已删除磁盘上的中间文件。

冷构建按10分钟间隔检查增量，排除最近2分钟的写入。新增达到512MiB或有变化且距上次发布满30分钟时，用3路传输发布快照。单独保存最后3份快照清单。只有编译、打包及Drive校验成功后，才能发布包含SDK的完整清单。最终发布使用8路传输。控制机保管长期凭据。实例只接收短期只读令牌和单文件上传会话。

先核对分支、提交、编译器摘要、GN参数、源码与输出目录及ccache配置。恢复后保留原来的out/Release_GN_x64。以同一清单在空目录实测完整恢复时，使用独立的空状态目录。shards.py restore会把完整测量结果按清单SHA-256保存在控制机的restore-measurements目录。已有部分下载或已安装的分片不能用于这项测量。仅当历史命中率超过50%、原恢复时间和完整恢复时间均低于构建时间的10%、测量在24小时内且分片数量和字节数吻合时，才使用该测量评估全量恢复。E2仍限制8GiB和180分钟。缺少测量时使用原自适应建议。

使用下载后的SDK验收时，在控制机执行以下命令。第二个参数为分支，首个参数为完整的产物SHA-256。测试会构建隔离的Nix环境，使用CMake链接并检查渲染进程、语言包、页面绘制和关闭状态。

```sh
bash ~/.forge/sdk-test/forge-test.sh "$sha" 8127
```
