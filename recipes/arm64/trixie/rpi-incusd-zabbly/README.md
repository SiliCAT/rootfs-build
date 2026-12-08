# rpi-incusd-zabbly：Debian Trixie / arm64 / Raspberry Pi、ZFS、Incus

主业务集中在 [recipe.sh](recipe.sh)，与其他配方平级、独立维护，不继承 memini 或
vm-incusd。输入是一个空的绝对目录，输出是已完成配置和清理的 rootfs；通用外壳负责
私有挂载命名空间、验收及最终 `.tar.xz` 归档，不创建 XFS 镜像、分区或 FAT。

## 供应链差异

本配方从已通过构建验收的 `test/rpi-incusd-dracut` 提交 `1da2cfa` 独立完整衍生，
不修改原 rpi-incusd、公共清理器、dracut、raspi-firmware 或 ZFS 实现。
仅将 Incus 供应链迁移至 Zabbly 6.0 LTS（Trixie / arm64），参考 vm-dracut-incusd：
复用已审核的签名密钥、bootstrap 内嵌密钥和最终独立 keyring + fingerprint，
incus-base/incus-client 优先级 700，Zabbly 其他包默认 -1；仍只显式安装 incus-base。
验收两包同版、版本形态、最低 1:6.0.5 和已认证 ARM64 索引匹配；额外 mask
incus-lxcfs.service 并验证 Incus 原生激活链接保持完整。ZFS 准入规则原样保留。
实际 ARM64 依赖闭包和实机启动仍需构建及部署验收；不自动初始化生产 Incus 或 ZFS。

## 工作流入口

从 **Actions → Build rootfs → Run workflow** 选择 `arm64-trixie-rpi-incusd-zabbly`。
共用入口自动使用 `ubuntu-24.04-arm` 和 `linux/arm64` Debian Trixie builder。
固定的 builder digest 是同时包含 amd64、arm64 的多架构索引；不使用 QEMU。
解析和候选查询作业仍可运行在 amd64 runner，因为它们不执行目标系统程序。

基础产物名为 `rootfs-trixie-arm64-rpi-incusd-zabbly-RUN_ID-ATTEMPT`，内含同名前缀的归档、
SHA-256、包清单、构建记录及校验清单。Summary 和诊断包中的回执与其他目标一致。
新版直接交付通用 dracut initramfs，不再进入旧 br-initrd 加工通路；本配方
不进入旧 br-initrd 候选通路。实际 Pi 启动必须单独验收。

## 保留的业务

- 保留 ARM64 kernel/headers、ZFS DKMS、Incus、存储与网络工具；新增 ZED、
  dracut/dracut-network 与 i2c-tools；显式安装 smartmontools。raspi-firmware 仍独立安装。
- 使用 Debian Trixie、updates/security、backports 和原 deb-src；持久
  05_zfs-series / 99_backports-policy 允许 zfs-linux 2.4.x、默认拒绝其他 Backports。
  不显式选择 Backports 或锁定 2.4.4，缺少合格版本即失败。
- 保留 `silicat` UID 1000033、sudo、SSH、root 锁定、en_US.UTF-8 locale 生成、
  America/New_York 时区、NBD/overlay/USBIP、ZRAM、易失日志策略。
  默认 LANG 统一为 `en_US.UTF-8`。
- 明确保留六个 Incus 服务/socket mask、ZED mask，以及原有 rsyslog、qemu-guest-agent、
  open-vm-tools mask；不初始化 Incus 存储池、网络或运行状态。
- 默认 mask `smartmontools.service`，保留原生激活链接，由实例初始化决定是否启用 smartd；
  不影响独立使用 smartctl。
- 不写入 root subordinate ID 范围，不写入 `90-zfs-arc-rpi4-4g.conf`；它们属于
  实例初始化。`incus-base` 的安装脚本会自动分配 root 范围，因此 mmdebstrap 返回后
  还会移除 subuid/subgid 及其 `-` 备份中的 root 条目；保留其他用户、注释及文件权限，
  不作整文件清空。最终验收同时检查活动文件和备份。

## 区域环境

统一 Debian Trixie 区域环境：显式安装 `tzdata`、`locales`，生成 `en_US.UTF-8`，
通过 `update-locale --reset LANG=en_US.UTF-8` 设置 `/etc/locale.conf`，并保留 `C.UTF-8`。
`/etc/localtime` 指向规范时区 `America/New_York`，由 `dpkg-reconfigure tzdata`
完成配置；不主动创建 `/etc/timezone` 或读写旧式 `/etc/default/locale`。
不设置全局 `LC_ALL`。构建验收检查软件包、locale 生成和字符集、默认配置、
`locale.alias`、时区链接、冬夏时区行为及 tzdata 的 zoneinfo 文件完整性。

## 内核、initrd、DTB 边界

内核和 DTB 来自目标 Debian 包，不从 runner 导出设备树，不重编译内核。
ZFS 只对 rootfs 内实际安装的内核和 headers 构建，检查 DKMS 状态、模块路径及
vermagic；不挂入 runner 的 `/lib/modules` 或 `/usr/src`，不加载模块。

dracut 的三份通用网络配置与 vm-dracut-incusd 一致；保留 nbds_max=1。
非 hostonly 构建、原生 systemd-networkd/NFS/NBD 启动，实例参数不写入 initrd。
验收检查真实 initramfs、Pi4 bcmgenet 与通用驱动；不承诺全部板型兼容。

保留 Debian raspi-firmware 原生 hook，不自行复制启动文件。最终 dracut 重建后，
raspi-firmware.py 对 /boot/firmware 的 kernel/initrd/DTB 副本进行一致性硬验收。
若副本陈旧或构建失败，停止发布；本衍生配方不改变原 rpi-incusd 的构建方式。
DTB 按板型提供一组文件，不承诺一个 DTB 适用于所有树莓派。该配方不设计启动服务端、
发布启动文件或配置运行期间的 boot 挂载。实际设备启动及网络行为需另行验证，构建
记录保持 `boot_tested: false`。

## 清理与失败处理

采用 builder-side rootfs-cleanup.py：包操作和 DKMS 后 T1-pre-boot，最终
dracut 后 T1-post-boot，mmdebstrap 返回后 T2 与 verify。保留原生包操作、
ZFS source:Version 全家族一致性、APT 索引匹配和模块版本检查。ZED 保留原生
激活链接但 mask，待实例审计后启用；不导入 Pool 或升级 Feature。
任何验收失败都不发布归档。构建通过不代表物理板启动已通过。
