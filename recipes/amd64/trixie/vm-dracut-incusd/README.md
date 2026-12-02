# vm-dracut-incusd：Incus + Ceph / NFS / NBD Root

## 产品差异与部署策略

以已通过 R6-A 构建验收的 vm-dracut-sandbox 为底本，独立维护本配方，不引入配方继承。保留原有 46 个显式软件包（包括 ceph-common、rsyslog、logrotate），仅新增 incus-base、apparmor、apparmor-utils，共 49 个显式包；不增加 systemd-container、ZFS、DKMS 或内核 headers 的显式安装业务。

Incus 使用 Zabbly Debian 13 amd64 `lts-6.0` 软件源；仅显式安装 `incus-base`，由发行版依赖解析安装 `incus-client`。静态签名公钥 `zabbly.asc` 取自 [IncusOS 上游仓库](https://github.com/lxc/incus-os/blob/de4ffe34d92cfc04648533db60af3dd8085ed086/mkosi.sandbox/etc/apt/keyrings/zabbly.asc)，指纹为 `4EFC590696CB15B87C73A3AD82CC8797C838DCFD`（续期至 2030-08-17）。APT 签名信任限定于该仓库，pinning 限定 `incus-base` 和 `incus-client`；构建期验证已安装的匹配版本来自该 LTS 索引、至少 6.0.5，并记录完整版本。保留软件源及公钥，不锁定某次构建号。

保留 rsyslog、qemu-guest-agent、open-vm-tools 的 mask，以及 incus.service、incus.socket、incus-user.socket、incus-user.service、incus-startup.service 和 incus-lxcfs.service 六个 Incus mask。安装阶段由 policy-rc.d 阻止常规服务启动；Zabbly 离线 postinst 完成原生 enable 后再 mask，不删除原生 Wants 或 Alias 链接（Issue #8 本配方局部实施）。不强制 enable static 单元。保留 Ceph 客户端原生用户、配置和 Debian 服务默认状态，不预置集群凭据。

使用同一个公共清理器、T1-PRE-BOOT、T1-POST-BOOT 和 T2；C06.01 清除 /var/lib/incus，无需另写清理逻辑。部署阶段按实例需要配置存储、subordinate ID、解除 mask 并初始化 Incus。建议独立提供 Incus 数据存储，实际 NFS/NBD Root 上的 Incus 初始化与容器运行需单独实测，不属于构建成功的证明。

## 通用网络启动

在 GitHub Actions 的 **Build rootfs** 中选择 `amd64-trixie-vm-dracut-incusd`。产物包含 rootfs 归档、每个目标内核对应的 `vmlinuz-<版本>` 与 `initrd.img-<版本>`、模块及驱动覆盖报告和 `SHA256SUMS`。NFS Root 将 rootfs 解包到 NFS 导出目录；NBD Root 将 rootfs 解包到由 NBD 发布的块设备上的文件系统。通过 iPXE 加载同一构建中的内核和 initramfs，两种启动方式共用镜像。

启动镜像统一使用 systemd-networkd。每个内核只需构建一份镜像，iPXE 传入 `ip=`、`ifname=`、`bridge=`、`vlan=`、`bond=` 和 `rd.route=` 所需参数。承载网络根设备的接口必须通过具名 `ip=` 配置静态 IPv4。其他接口的 DHCP 由部署方在正式系统按需配置。镜像不预设任何接口名或地址。NFS 服务器和导出路径由 `root=nfs4:服务器:/导出路径` 显式提供，附加 `rw` 或 `ro` 控制根挂载方式。IPv6 和 DHCP 启动网络根设备不在验收范围内。

下例使用文档保留地址，请替换成部署参数。直连和桥接的两组静态参数可加载相同文件。

```text
ifname=bootnet:52:54:00:12:34:56 ip=192.0.2.42::192.0.2.1:255.255.255.0::bootnet:none root=nfs4:192.0.2.20:/vm-root rw
ifname=bootnet:52:54:00:12:34:56 bridge=br0:bootnet ip=192.0.2.42::192.0.2.1:255.255.255.0::br0:none root=nfs4:192.0.2.20:/vm-root rw
```

多条 `ip=` 可以同时使用。把 IP 配在承载流量的桥、VLAN 或 Bond 上，成员口随拓扑配置。initramfs 在有接口完成 IPv4 配置后开始尝试挂载 NFS，因此未配置地址的 VLAN 下层口不会阻塞启动。需要确保首次 NFS 连接就走指定接口时，应让其他接口的初始路由无法到达 NFS 服务器，并用 `rd.route=<服务器>/32:<下一跳>:<接口>` 安装预期路由。下一跳必须能从该接口到达。

正式系统的 networkd 相关服务保留 Debian 软件包安装后的状态。静态地址和路由随内核网络状态跨 `switch_root` 保留。正式系统配置其他接口时，应保持网络根设备出口及其路由。发布产物中的静态检查报告列出实际收录的 dracut 模块、必需驱动和典型硬件的固件覆盖缺口。

## NBD Root

使用 dracut 原生 `95nbd`，不添加自定义模块或启动服务；正式系统保留 busybox-static，但 initramfs 排除 BusyBox。内核 NBD 模块配置为 `nbds_max=6`，根设备使用 /dev/nbd0，/dev/nbd1–5 可由部署方用于其他数据设备。支持目标文件系统 XFS、Btrfs、EXT4；初始验收针对直接在 NBD 整盘上创建的文件系统，而非分区/LVM 根设备。

将与内核及 initramfs 配套的 rootfs 解包至对应文件系统；NBD 服务端发布该块设备。不得同时由多个客户端读写同一个非集群文件系统。启动时由参数声明连接，不在母版固化服务器、端口或导出名称。

沿用上面的具名静态 IPv4 网络参数，加入 `rd.neednet=1` 并选择下列 root 参数之一（地址、端口和名称为示例）：

```text
root=nbd:192.0.2.20:ROOTFS:xfs:rw
root=nbd:192.0.2.20:10910:xfs:rw:-name,ROOTFS
root=nbd:192.0.2.20:ROOTFS:btrfs:rw,subvol=rootfs
root=nbd:192.0.2.20:ROOTFS:ext4:rw
```

具名导出默认使用 TCP 10809；非标准端口与具名导出的组合通过最后一段 nbd-client 参数传入，是基于 dracut 106 源码及 Debian nbd-client 接口推导的用法，必须实际启动验证。可用 ro 替代 rw 进行只读挂载实验；文件系统挂载只读并不等同于服务端块设备只读。

根 NBD 连接由 dracut 管理，不将 nbd0 重复加入 /etc/nbdtab 或启用 nbd@nbd0.service。部署方应保证正式系统网络配置不拆除根设备所依赖的地址、路由和拓扑，并在可抛弃镜像上检验关机、重启及断线行为。原生 persistent / systemd-mark / shutdown 机制不构成无损重连保证。

通用 IPv4 wait-online 配置源位于 /etc/dracut.conf.d/universal-network/90-dracut-ipv4.conf；生效的 systemd drop-in 仅在 initramfs 内。网络策略内容和 NFS 路径保持不变。

## 区域环境

统一 Debian Trixie 区域环境：显式安装 `tzdata`、`locales`，生成 `en_US.UTF-8`，
通过 `update-locale --reset LANG=en_US.UTF-8` 设置 `/etc/locale.conf`，并保留 `C.UTF-8`。
`/etc/localtime` 指向规范时区 `America/New_York`，由 `dpkg-reconfigure tzdata`
完成配置；不主动创建 `/etc/timezone` 或读写旧式 `/etc/default/locale`。
不设置全局 `LC_ALL`。构建验收检查软件包、locale 生成和字符集、默认配置、
`locale.alias`、时区链接、冬夏时区行为及 tzdata 的 zoneinfo 文件完整性。
构建期仍裁剪应用翻译，仅精确保留 `/usr/share/locale/locale.alias`。

## 启动验收

对同一份内核与 initramfs 切换启动参数，记录以下结果。

- 普通接口以静态 IPv4 启动并挂载显式指定的 NFS Root。
- Bridge、VLAN、Bond 分别作为三层出口。使用 `ip -d link` 核对成员关系、VLAN ID 和 MTU。
- 两个接口均可达 NFS 服务器时，`ip -4 route get <服务器>` 的 `dev`、`src` 及适用时的 `via` 与预期一致，实际 NFS 连接使用该路径。
- 对比 initramfs 和正式系统网络服务启动后的拓扑、地址及路由。用 `findmnt /` 检查 NFS 和挂载模式，实际读写验证连接持续可用。记录正式系统网络服务状态及其对 NFS 链路的影响。

- NBD Root：分别验证标准端口具名导出和非标准端口具名导出，XFS、Btrfs（含 subvol）及 EXT4 启动；以 `findmnt /`、`lsblk`、`cat /sys/module/nbd/parameters/nbds_max` 和实际读写确认设备及挂载状态。
- NBD Root：复用直连及桥接网络参数，检查 switch_root 后连接持续可用；正常关机、重启及服务端连接释放；异常测试只用可抛弃镜像。
- 构建静态验收不等于启动验收；以上测试结果在实际运行后另行记录。
