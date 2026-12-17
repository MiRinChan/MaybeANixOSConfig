# 临时GCE编译机

[新机器获取固定SDK、恢复控制机及检查用户服务](recovery/README.md)

分别激活rins的NixOS配置和mirin的独立Home Manager配置后，执行以下只读检查。首次使用需先执行`gcloud auth login`，选择项目所属账号。不要把凭据放进仓库。

```sh
systemctl --user status gce-cache
gce-build status
gce-build check
gce-build check --profile small
gce-build check --profile cef-e2
```

本机状态目录为`~/.local/state/gce-build`，权限0700。已有project.json记录project和billing，后者仅填账单ID。cache.key是本机私钥，权限0600。迁移时安全备份，轮换后同步更新Windows/System32/nix.nix的公钥。rclone使用现有gdrive配置。服务仅监听127.0.0.1:17891。普通构建可加`--extra-substituters http://127.0.0.1:17891`。云构建已自动加此选项。当前主机已将该地址和Attic加入系统缓存源。

## 每次运行前

默认us-central1-a，c4-standard-48，500GB Hyperdisk Balanced启动盘。cef-e2用于已有兼容缓存的分支，使用e2-standard-8和250GiB pd-balanced，要求已有缓存，最多恢复8GiB，最多运行180分钟，编译并发为6。small仅供Nix，使用e2-standard-8和150GB pd-balanced。通过Google IAP转发SSH，要求当前账号有IAP隧道权限且VPC允许IAP访问TCP 22。公网IPv4用于下载依赖。脚本不创建防火墙规则。需允许实例元数据SSH密钥和guest attributes。只构建可信源和可上传到私人Drive的闭包。

1. 在Cloud Billing确认仍为免费试用。核对项目、账单、可用于Compute的剩余抵免额、到期日和未出账用量。按账单币种计算。只计入期限覆盖本次任务的赠金，扣除其他负载预留。不要将每月权益重复计入余额。已升级付费账户时禁止运行。
2. 核对所选区域报价、外部IPv4、磁盘容量和性能、网络出站及其他费用。按最坏情况预留数据回传费用。按区域核对C4的CPUs per VM family剩余量。regions.describe未提供该维度。检查命令还核对全区CPU、磁盘、地址、机型和Drive空间。配额通过不保证库存。
3. 在状态目录手工创建一次性budget.json。下面的零值会阻止启动。project和billing应与project.json一致。checked和expires为Unix秒，分别表示余额核对时间和所用赠金中最早的到期时间。金额全部使用同一币种的整数单位，日元可用整日元。credit为保守可用余额，hourly为整机每小时费用上界，transfer为本次所有额外费用上界，cap为单次上限。c4_free为实查区域C4剩余核数。仅在确认免费试用时将trial_confirmed改为true。

```json
{"project":"","billing":"","profile":"c4","zone":"us-central1-a","checked":0,"expires":0,"trial_confirmed":false,"credit":0,"hourly":0,"transfer":0,"cap":0,"minutes":0,"c4_free":0}
```

核对后15分钟内有效。赠金需剩余超过7小时。运行10至360分钟，另计10分钟余量，估价不能超过cap，cap最多为余额一半。启动前消耗预算文件。此检查依赖人工输入，无法实时阻止出站超支或检测其他项目支出。Google预算告警无法硬性封顶。要求绝不扣款时保留免费试用，无法确认时不要启动。

## 按需调度Nix构建

先查看单个目标的计划。以下命令不会创建实例。第二条命令会实际获取或在本机构建输出。

```sh
~/.forge/gce-build auto ~/nixos-config#cef8078 --plan --gce
~/.forge/gce-build auto ~/nixos-config#cef8078
```

`local`表示输出已在本机。`substitute-or-local`表示交给本机Nix尝试替代或构建，包括缓存查询异常的情况。`build`表示Nix明确列出了需要构建的目标派生。计划中的`request_gce`只说明调度意向，不代表预算或配额已通过。

需要付费构建时，显式运行`~/.forge/gce-build auto .#myPackage --gce`。仅支持small机型和默认区域。此命令锁定派生及输出名，检查一次性预算、配额和已有实例，创建前再查一次缓存。缺少预算时停止。普通rebuild不会调用此调度器。

IAP断线后最多重试两次，重连沿用已验证的主机密钥。任务记录位于`~/.local/state/gce-build/$(cat ~/.local/state/gce-build/latest-nix-job)`。取消和超时会核对实例与磁盘归属后清理。`finished.json`含有`stopped: true`时表示任务中止，不能当作成功。上传失败时保留硬性删除时限。

## 发布和查询Nix输出

远程Nix任务自动发布输出。要手动发布一个可信的本机输出，可使用以下命令。发布会签名并上传整个运行时依赖闭包，请先确认其中不含秘密或不应共享的文件。

```sh
out=$(nix build --no-link --print-out-paths .#myPackage)
~/.forge/gce-build cache-publish "$out"
~/.forge/gce-build cache-info "$out"
```

本机保留签名私钥。Attic使用forge公钥，Drive使用mirin-gce-1公钥。Drive路径为`gdrive:gce-build/nix`。先写入并回读校验nar目录，再写入并校验元数据。每个来源各用一个空白Store恢复，禁用构建和其他缓存，逐一比较输出的NAR SHA-256。暂存和恢复需要至少两倍的闭包大小，另留5GiB。

`cache-info`读取本机最后一次验证成功的发布记录，不查询实时可用性。每次发布的记录保留在任务目录的`verified-cache.json`中。来源为发布时的本机Store或GCE任务，GCE任务也可能复用已有依赖。发布失败不会覆盖上次成功记录。远程任务另以`finished.json`记录清理结果，发布成功本身不能证明实例已删除。

## 启动与恢复

以下命令会创建计费资源。每次只选一条，按需指定`--zone`。先确认目标确实需要编译。已在本地或缓存中的Nix目标可能直接复用。

```sh
gce-build nix --profile small --create .#myPackage
gce-build cef --profile cef-e2 --create 8078
gce-build cef --create 8078 --restore-gib 32
```

## CEF环境

本机和云端都使用Ubuntu 24.04、用户builder、源码目录`/home/builder/work/src/chromium/src`和同一份env.sh。8078固定到CEF 69a489b和Chromium 156.0.8078.129。仅生成Release_GN_x64。两端使用同一份Chromium Clang、ccache 4.9.1和LANG=C.UTF-8。编译器按内容校验，CCACHE_BASEDIR为/home/builder/work，ccache上限为100 GiB。不同语言环境会改变缓存键。统计命中率时要分开看首次编译和恢复后的编译。

云端准备前要求启动盘至少有400 GiB可用，源码同步后至少有260 GiB。Drive要求预留150 GiB。首次恢复最多选取8 GiB，后续按上次命中率、恢复时间和编译时间调整。命中低于10%或恢复时间大于估计节省的时间时减半。命中高于50%且恢复用时低于编译时间的10%时加倍。默认上限32 GiB，可用--restore-gib降低上限，0跳过恢复。按分片内最新写入时间排序。这是初始策略，完整构建样本不足时不能判断最优容量。

## Drive快照

命名空间为`gdrive:gce-build/cef/8078/v2`。objects存放按ccache键前缀分组的确定性tar分片。通常每片512 MiB到1 GiB，小缓存和分布不均时会偏小。artifacts存放以SHA-256命名的libcef.tar.zst。manifests按纳秒时间和内容哈希命名，记录每片的前缀、时间、大小、条目数、校验和、产物哈希和构建统计。未选中的旧分片仍保留。只在新增对象全部完成且Drive报告的大小和SHA-256匹配后发布清单。读取时选择最近完整版本，保留之前的清单和分片。

默认8路传输。Drive限流时降低并发，连续成功后逐步恢复。上传保存可续传会话，下载使用Range。中断后在相同机器上使用相同状态目录重试。跨实例只复用已完成的对象。状态目录包含临时授权信息，保持0700，不要提交。已安装分片按文件校验，未变更时跳过。恢复应在编译启动前完成。metrics.jsonl保存传输统计，云端任务的统计也会写入清单。

在本机工具目录运行以下命令。恢复到独立目录，不覆盖正在使用的缓存。

```sh
state="$HOME/.local/state/gce-build/cef-8078-v2"
python3 shards.py restore "$HOME/cef-restored" --state "$state" --max-gib 8
python3 shards.py gc "$HOME/cef-restored" --state "$state"
```

gc默认仅列出无人引用、已超过7天的对象。确认无其他控制机写入同一目录后，附加--apply将其移至Drive回收站。所有历史清单均为保留根，清单缺失、损坏或变化时停止回收。不会自动删除历史产物。

## 权限、计费和退出

仅本机使用现有gdrive配置。专用无密钥账号cef-cache-reader仅可读取objects目录。当前账号通过仅含iam.serviceAccounts.getAccessToken的自定义角色取得15分钟drive.readonly访问令牌。SSH传递短期令牌、单文件上传会话和元数据。云机直接与Drive交换文件。上传会话可写单个对象，禁止记录到日志。切换分支需单独配置对应objects目录权限。首次发布前先校验授权。上传时本机必须在线。Google将虚拟机向[Google Drive的流量列为免费](https://cloud.google.com/vpc/network-pricing)，不包括其他公网传输、磁盘、IP或计算费用。

Nix使用IAP、固定SSH主机公钥和ssh-ng。ubuntu的builder加入nix-users后新建连接。构建结果回本机签名，先上传nar再发布索引。成功后核对实例ID、标签和启动盘，删除实例并复查磁盘。异常时云端硬时限仍生效，未完成的上传有丢失风险。试用账户不升级。代码构建与激活分开，变更配置后需要单独激活Home Manager和NixOS。

## 8078缓存兼容性和恢复

本地复用测试中，原目录的1300次调用全部直接命中。改成out/CacheTest后，命中率降至0.95%。恢复原目录后，阶段吞吐量从约8.5升至51.2步/秒。不能用阶段吞吐量推算链接和打包耗时。

云端准备阶段固定CEF、depot_tools和自动化脚本版本。恢复前和编译前均执行profile8078.sh。脚本检查源码实际路径、Git提交、ccache配置以及ccache、Clang、LLD和out/Release_GN_x64/args.gn的SHA-256。不匹配时停止。先构建cef_resources并确认生成gen/cef/grit/cef_resources.h，再构建cefclient和chrome_sandbox。保留hash_dir=true。8078和8127保持原有缓存规则。

新分支使用cwd-v1。Docker和GCE共用scripts目录中的env.sh与cef.sh。在GN生成前执行`forge_cef_profile "$branch"`。cef-ccache.sh将当前输出目录映射到/build，同时设置-ffile-prefix-map和-fdebug-prefix-map。保留CCACHE_BASEDIR、compiler_check=content和hash_dir=true。默认仍使用/home/builder/work/src/chromium/src和out/Release_GN_x64。清单记录包装脚本的SHA-256。仅在映射规则、源码版本、编译器和GN配置匹配时允许等价目录复用。旧分支不迁移。不同Chromium版本仍单独管理。

隔离测试脚本为recovery/path-probe.py。把可信的Ninja编译命令列表挂载至/commands，把cef-ccache.sh挂载至/wrapper，只读挂载源码卷至/home/builder。脚本仅在临时目录创建缓存。8127的5条Release编译命令在改名和换工作目录后分别命中5次，未映射时各命中0次。目标文件和依赖文件与直接调用Clang的结果一致。样本不能代表完整构建的命中率。

编译期间，快照定时器每10分钟检查一次。跳过最近120秒内变化的条目。稳定增量达到512MiB，或有变化且距上次提交已满30分钟时，以3路并发上传。snapshots保留最近3份完整清单。最终上传用8路并发，复用已有分片并写入manifests。恢复时按清单顺序叠加。默认读取最终清单。中断后可使用以下命令将最近的中途快照完整恢复到独立空目录。使用前检查可用空间。

```sh
python3 shards.py restore "$HOME/cef-recovery" --state "$HOME/.local/state/gce-build/recovery" --snapshot --full
```

## 私有构建中心

连接Tailscale后打开http://100.114.51.4:8796/。只允许同一Tailscale账号的设备和主机回环地址访问。在构建操作中选择分支和模式，点击开始构建直接提交任务。停止构建会直接删除当前任务的临时实例和启动盘，未上传的进度会丢失。已发布的Drive对象和清单保持不变。页面不能传入命令、项目、机型或磁盘信息。

网页模式使用本机board-policy.json中的固定赠金预算。每次启动预留300日元，最多3次。预留不会自动释放或续期。该预算基于上次核实的余额，无法实时感知其他消费或账单升级。手动CLI仍使用15分钟内核对的一次性预算。NixOS必须在线，保留SSH和Google登录状态。本机每8秒查询控制操作，每30秒发送筛选后的构建事件。指令90秒后过期。Lightsail不保存Google或Nix凭据。不可将服务暴露到公网。

使用`gce-build status`查看进度。未激活Home Manager时使用`~/.forge/gce-build status`。当前独立用户服务优先于声明式服务。隧道断开不代表实例已删除。

## Attic

本机Attic服务只监听127.0.0.1:17892。forge缓存允许回环读取，上传需要本机签发的30分钟令牌。构建机拿不到签名密钥。使用`gce-build cached .#package`在本机按需添加Attic和Drive及其公钥。临时Nix构建使用相同的读取配置。系统仍保留原有公共缓存源。Attic服务配置、数据库、签名材料和分块数据保存在~/.local/state/gce-build/attic，权限0700。迁移时需要安全保留该目录，勿上传到公开仓库。

Nix输出先在本机推送至Attic并验证签名，Drive仍保留独立签名的标准二进制缓存。页面上的完整验证时间由nix_inventory.py生成。避免自动反复下载全部历史NAR。

## 获取构建产物

在控制机上打开Forge的单次构建详情，复制“获取SDK”命令。新机器配置好同名的只读Drive远端后，可从已发布的清单重建索引。无需复制控制机的历史记录或签名私钥。CLI会校验压缩包，首次解压后复用目录。不要修改共享目录。需要修改时先复制到项目工作目录。

```sh
tool="$HOME/.forge/gce-build"
CEF_ROOT=$("$tool" fetch 129c58fe) || exit 1
export CEF_ROOT
cmake -S . -B build -DCEF_ROOT="$CEF_ROOT"
"$tool" fetch 129c58fe --archive
```

本机已发布的Nix包固定到#129c58fe。系统激活前使用下列命令。若缓存不可用，先通过`"$tool" fetch 129c58fe --nix`将校验后的源包加入store。构建SDK不会重新编译Chromium。

```sh
"$tool" cached "$HOME/nixos-config#cef8078"
nix run "$HOME/nixos-config#cef8078-env" -- ./your-app
```

其他flake通过输入引用此配置仓库。将`inputs.rins.url = "path:/home/mirin/nixos-config";`加入flake输入，在Linux x86_64的派生中用`cmakeFlags = [ "-DCEF_ROOT=${inputs.rins.packages.x86_64-linux.cef8078}" ];`。程序仍需按CEF要求部署Resources、locales和辅助文件。运行环境只设置CEF_ROOT及动态库路径。更新版本时显式更新包的SHA-256和消费项目的flake.lock。

系统配置生效后，普通rebuild会按store路径自动查询Attic和Drive，仍需在配置中声明实际要使用的包。仅命中相同输出路径时跳过构建。Home Manager独立激活后也可直接调用`gce-build`。临时实例不需要接收Drive长期凭据。

## 查询版本和固定SDK

```sh
~/.forge/gce-build releases --refresh
~/.forge/gce-build releases --branch 8078 --json
~/.forge/gce-build fetch build-6752b9bf129c58fe --archive
~/.forge/gce-build fetch 277279fe --nix
```

索引来自各分支的正式manifest。刷新只读取清单，忽略中途快照。默认读取本机索引，未找到时查询Drive。遇到同版本多份产物或短编号冲突时，使用完整构建编号或SHA-256。下载中断后重复执行同一命令，从已有字节继续下载。只有摘要一致的归档才会进入SDK缓存。版本号和SHA-256应从同一条记录取得。

下面的表达式引用本地构建#277279fe。先执行上面的`--nix`命令。已有允许使用该归档的pkgs时，直接传入即可。使用默认nixpkgs策略时，requireFile会将该归档视为受限输入。以下示例只允许这一份归档。

```nix
let
  sha256 = "277279fe9351b51d398023119ff961e7abd12a0b261e335f5749b1dd183bc928";
  pkgs = import inputs.nixpkgs {
    system = "x86_64-linux";
    config.allowUnfreePredicate = p: p.name == "${sha256}.tar.zst";
  };
in
  inputs.rins.lib.mkCefSDK {
    inherit pkgs sha256;
    version = "156.0.34";
  }
```

该函数只支持Linux x86_64的Minimal Release SDK。固定哈希决定实际输入，version用于包名。控制机本地索引位于`~/.local/state/gce-build/releases-v1.json`，由文件锁和原子替换保护。每次发布使用不可变的独立清单，不覆盖其他构建记录。完整SHA-256可用于独立核对，清单摘要不等于发布者签名。

## 分支预检

```sh
~/.forge/gce-build profiles
~/.forge/gce-build profiles 8127 --verify
```

以上命令不创建实例。`--verify`核对固定CEF提交的兼容性文件、Chromium标签对应提交、depot_tools版本和自动化脚本摘要。它不验证整套编译或GCE库存。当前固定8078和8127两个分支，其他分支须先在cef_profiles.py登记。不再接受浮动master或未经验证的数字分支直接启动。

8078保留原有工具链哈希检查和E2热缓存条件。8127已配置E2冷构建和热构建，尚未完成云端整包验证。仪表盘支持已登记分支的E2任务。各分支单独保存缓存。恢复前比较提交、路径、Clang、GN参数和ccache配置。环境不同则E2停止恢复，C4跳过不兼容分片。旧8078清单依赖profile8078.sh独立校验。

## E2冷构建

以下检查不会创建实例。

```sh
~/.forge/gce-build plan 8127
~/.forge/gce-build check --profile cef-e2-cold
~/.forge/gce-build profiles 8127 --verify
```

plan以本机8078冷构建耗时为基线，显示1倍、1.25倍、1.5倍和2倍耗时。另加45分钟准备、传输及清理。超过6小时的金额是假设能运行到结束的比较值，实际任务到期将被销毁。每小时0.31美元为估算，未计额外流量、税费或赠金。check只检查账单绑定、配额、机型和Drive空间，无法确认实际可用赠金。

冷构建只允许us-central1-a的e2-standard-8、250GiB平衡盘和6并发。启动前需单独核实余额并准备前述一次性预算，字段应包含`profile=cef-e2-cold`、`branch="8127"`、`currency=JPY`、`minutes=360`。hourly不得低于70日元，transfer不得低于60日元。按真实最坏情形向上调整，两项最低预留加10分钟余量合计492日元，仍受余额一半限制。网页热构建额度不能用于冷构建。

仅完成上述检查且确需计费构建时执行`~/.forge/gce-build cef 8127 --profile cef-e2-cold --create`。不会载入旧缓存。仅冷构建临时机使用16GiB的ccache上限，保留本机原配置。准备前要求205GiB可用空间，源码同步后要求110GiB。命令返回前保持控制进程在线。超时不保证保存未发布的进度。

已有完整兼容缓存的分支可使用独立的cef-e2热构建预算。恢复范围超过自适应建议或8GiB上限时拒绝启动。8078的网页热构建额度只适用于该分支。网页可以停止正在运行的E2冷构建，停止会丢失未上传数据。

## 从网页启动分支构建

打开私有仪表盘的“构建操作”，选择CEF分支和“复用缓存”或“冷构建”。当前网页只允许e2-standard-8，使用250GiB平衡盘。版本、提交和费用随选择更新。点击开始即提交，不另设审批步骤。运行时只能停止当前实例。

8078复用缓存沿用原有额度。其他组合读取控制机的一次性budget.json，需包含匹配的branch字符串、profile及布尔值`"web":true`，并满足原有预算、有效期和区域检查。热构建时限180分钟，冷构建360分钟。此预算不会发送到Lightsail。匹配的预算只能使用一次，内容发生变化时旧请求失效。修改后可等待下一次状态同步，或执行`systemctl --user start cef-board-sync.service`。未核实实际可用赠金时不要生成预算文件。

网页根据本机版本索引判断是否有同提交缓存，实际启动前仍要在控制机检查Drive清单、分片、配额和预算。费用估算不构成账单上限。网页不接收任意命令、实例类型、项目、时限或金额。

## NixOS运行环境与渲染验证

`nix run ~/nixos-config#cef8078-env -- ./your-app`选择Forge的8078。构建项目时使用`CEF_ROOT`查找SDK。启动时，包装器将包含libcef.so、ICU数据、语言包和V8快照的`CEF_RUNTIME`放在动态库搜索路径首位。如果应用显式设置资源目录，将`resources_dir_path`设为`CEF_RUNTIME`，将`locales_dir_path`设为其下的`locales`。子进程入口由应用实现。测试程序通过同一可执行文件调用cef_execute_process。

固定其他SDK后，使用`inputs.rins.lib.mkCefRuntime { inherit pkgs sdk; }`创建对应的运行环境。其入口为`bin/cef-env`。每个项目应同时固定SDK摘要与配置仓库的flake.lock。编译头文件和加载的库必须来自同一SDK。

```sh
cd ~/.forge/sdk-test
bash build-env.sh
bash test.sh
```

测试需要本机的CMake、C++编译器、Make、Bubblewrap、Xvfb和FFmpeg。首次准备需要已导入的8078包或对应的Nix缓存。第二份输入来自CEF上游Linux64 Minimal二进制发行包，仅供隔离测试。下载与解包校验见build-env.sh。未向Forge发布此包。渲染在独立网络和PID命名空间内使用Xvfb，关闭GPU。测试比较CEF API哈希，检查独立渲染进程、中文语言包、页面脚本绘制的颜色标记及正常退出。输出在test156/frame.png和test158/frame.png。未测试硬件加速、外网访问或完整桌面集成。

## 推送后登记，手动预构建rins

将配置和flake.lock提交并推送到MiRinChan/MaybeANixOSConfig的master。GitHub Actions工作流forge-ready.yml仅记录完整提交号，无需检出、凭据或私网访问。控制机的forge-candidates.timer每5分钟查询一次成功记录。仅本地提交或推送到其他分支都不会触发。控制机离线时，恢复后会检查最新提交。

在私有仪表盘选择“构建操作”，核对master提交号，再点击预构建。控制机求值并核对两个输出。GCE 使用同一条 `nix build` 并行调度 `nixosConfigurations.rins.config.system.build.toplevel` 和 `homeConfigurations.mirin.activationPackage`，合并运行时闭包并去重，两个输出均通过缓存验证后才标记完成。失败不会回退到本机编译。每月最多4次，每次预留750日元，最长3小时。失败也占一次。此预算独立于CEF，属于估算，不能限制Google最终账单。也可以在终端操作。

```sh
~/.forge/gce-build prewarm sync
~/.forge/gce-build prewarm status
# 将下方变量设为你刚才查看的完整40位提交号
~/.forge/gce-build prewarm build "$rev"
```

启动时再次查询远端master。发现更新则拒绝旧请求。运行中锁定源码。GCE直接向gdrive:gce-build/nix/nar上传缺少的压缩包。控制机检查Drive的SHA-256和大小，确认实例清理后在本机签名，先发布依赖，再发布系统入口。此流程只发布到Drive。记录位于~/.local/state/gce-build/prewarm/runs。若仅签名或发布失败，重试可复用已清理任务的上传结果。

显示就绪后，检查本地HEAD、flake.lock和工作树是否与该提交一致。照常执行nh os switch ~/nixos-config --ask。Nix通过http://127.0.0.1:17891按需查询签名元数据并下载缺少的路径。若刚查询过缺失的路径，Nix可能暂时保留未命中记录。预构建不会切换系统。

## CEF自动预热

forge-cef-watch.timer每天检查Linux64稳定版，只选择最新主版本。已覆盖的主版本、旧分支补丁、测试版和单独的Chromium推送不会触发。按上海自然月最多两次，每次预留750日元，合计1500日元。即使失败也保留名额，同一主版本不会自动重复。此上限用于调度估算，不能代替云账单限制。

控制机只在prewarm/cef.json为waiting-budget时等待赠金核验。由本机定期核验任务在免费试用有效期内，核实Google Cloud控制台显示的实际项目、账单账户、剩余试用赠金、期限、现有实例、配额和当期费用。使用前重新核对发行版本、候选清单和prewarm/receipts。无法确认或有自付风险时停止。绝不把旧余额的核验时间更新为当前时间。仅在有新鲜证据时创建~/.local/state/gce-build/prewarm/budget.json。用0600权限原子创建，不覆盖现有文件，不使用普通构建的budget.json。

字段project和billing来自核验过的project.json，prewarm为candidate.json的完整version，branch为Chromium版本第三段字符串。checked为实际核验时间，expires为真实赠金到期时间的保守下界，均为Unix秒。credit只能填确认可用且扣除其他预留的整数日元，至少1500。trial_confirmed须为true。固定profile为cef-e2-cold，zone为us-central1-a，currency为JPY，minutes为360，hourly为80，transfer为250，cap为750。若这些预留不足，停止。不要填web、authorized_pool或resume_snapshot。15分钟内运行下列命令，过期则停止。

```sh
systemctl --user start --no-block forge-cef-watch.service
~/.forge/gce-build prewarm status
~/.forge/gce-build status
```

此服务只向实例传递固定的版本信息、临时读取授权及单文件上传会话。成功后使用recovery/accept-cef.py和实例、磁盘列表核验。时限到达可能只保留中间快照。没有完整SDK时不能标记发布成功。

手动选择版本时，先运行`~/.forge/gce-build cef-version 158.0.7`。命令核对公开稳定版索引及上游源码，不创建实例。相同短版本号存在多个提交时，改用带Git和Chromium信息的完整版本。已有SDK优先按完整构建编号获取。显式构建需要对应的普通一次性预算，额外包含version完整版本及branch。使用--profile cef-e2或--profile cef-e2-cold并加--create。热构建要求匹配的缓存，版本可解析不保证任意旧版均适配当前工具链。
