# Rootfs 公共清理规则证据与演化记录

状态：R5 E02 实物取证，2026-11-30。
上位规范：[Debian Trixie Rootfs 公共身份及状态清理技术规范](rootfs-common-cleanup-spec.md)。

## 1. 职责与维护原则

最大化公共清理机制，最小化专属清理代码，同时完整保留各配方独立的产品策略。

上位规范回答“必须满足什么状态”；本文回答“为什么形成这条规则、证据来自哪里、如何判定、何时需要重审”。实现和测试负责执行判据，不应成为唯一的设计知识载体。按对象语义和产物类型组织，不按配方名建立豁免。相同语义可以跨配方复用，但 rootfs、dracut、initramfs-tools、firmware 的实际文件形态必须分别验证。

### 规则记录契约

每项记录包括稳定 ID（Cxx.xx-E序号）、关联规范条目、状态、实际观察及出处（Commit、Run ID、日志行、包版本若已证实）、生产者及源码依据、形成原因、适用范围与阶段、拟定或最终判据、反例、实现及测试位置、真实产物验收与重审条件。一个对象的语义有实质变化时补充记录，不覆盖既有证据。无证据的版本或文件正文标记未知。

状态：候选（尚待取证）→ 已定案（判据获认可）→ 已实现（含正反例测试）→ 实物验收（注明实际覆盖的配方、版本与阶段）。状态不是凭构建成功自动提升；旧规则的新增实验证据可以直接补记，不必重新发明规则。

规则类别：构建污染（REMOVE/RESET）、合法原生状态（KEEP/VERIFY_ONLY）、配方产品策略（配方独立验收）、构建生命周期及边界（阶段、失败传播、审查覆盖）。不能将“来自软件包”“与 rootfs 相同”“文件名看似通用”单独当成放行依据。

## 2. 实验索引

| 实验 | 源码基线 | Run ID | 结论 |
|---|---|---|---|
| R1 schroot | b3e3ed6 | 46477063268 | 旧接口、T1 分段 fixture 及真实无内核构建通过（前轮审核） |
| R2 schroot | dedf3fd | 46479802142 | 原生 DPKG 精确退出真实验证；临时 APT 仅 fixture（前轮审核） |
| R3 schroot | fc999f3 | 46489352330 | CPIO fixture 与无内核回归通过；真实 dracut 未验收（前轮审核） |
| R4 vm-dracut-sandbox E01 | ab133f9（本轮计划基线，ZIP 无独立产物引用记录） | [46493147461](https://github.com/SiliCAT/rootfs-build/actions/runs/46493147461) | 178 项测试通过，pre-boot、最终 dracut 和 post-boot 文件清理运行；C04.06 拒绝镜像，未进入 T2/verify/归档 |

| R5 E02 vm-dracut-sandbox | 98df988（本轮计划基线，ZIP 无独立产物引用记录） | [46498351685](https://github.com/SiliCAT/rootfs-build/actions/runs/46498351685) | 179 项测试通过；dracut 106-6，C04.06-E01 真实匹配通过；shadow 检查阻断，未进入 T2/verify/归档 |

R4 E01 依据用户提供的 diagnostics ZIP `logs-rootfs-trixie-amd64-vm-dracut-sandbox-46493147461-1.zip`。其中 build.log 为 `work/rootfs-build.EnhA7pcp/build.log`，以下行号按原始文件计数；该 ZIP 不含 initramfs、包版本清单或 artifact-reference.json。不得以此推断镜像实际文件正文或最终产品能力。CI 日志是观察证据，不是源文件或完整镜像的替代品。

R5 E02 依据 diagnostics ZIP `logs-rootfs-trixie-amd64-vm-dracut-sandbox-46498351685-1.zip`，`work/rootfs-build.s6OODwGW/build.log` 1187 行，`workflow.log` 2012 行。ZIP 无 initramfs、shadow 正文及独立产物引用记录；不能从文件路径或计划基线推断完整产物验收。

## 3. 规则索引

| ID | 对象 | 状态 |
|---|---|---|
| C04.06-E01 | dracut Btrfs 模块生成的内嵌驱动预加载参数 | 已实现，R5 E02 真实镜像单项验收通过 |
| C04.06-E02 | initramfs shadow 原生未初始化凭据标记 | 条件式判据已实现；单元测试及真实字段验收待完成 |
| C08.07-E01 | APT/DPKG 构建临时片段精确退出 | 已实现；R4 post-boot 实物观察通过，最终验收待完成 |
| C06.02-E01 | Ceph rbdmap、状态目录 | 既有规则，新增 R4 实物观察 |
| C06.04-E01 | NFS state 空文件 | 既有规则，新增 R4 实物观察 |
| C01.00-E01 | 启动镜像生成前的身份收敛 | 已实现；真实生成时序通过，镜像最终验收待完成 |
| C09.01-E01 | mmdebstrap 临时 APT 文件与失败诊断时序 | 待调查，不改变规则 |

## 4. C04.06-E01 — dracut 原生 Btrfs 驱动预加载参数

**状态：R5 E02 真实镜像单项验收通过。** 原始 E01 正文未保存，但 E02 的实际镜像满足精确判据，确认 dracut 106-6 的本次产物适用。

### 观察

R4 E01 build.log 892–1007：逐内核执行 dracut，967 行模块列表包含 btrfs；1002 行记录 early-microcode 生成业务，1005 行使用 zstd，1006 行记录镜像创建完成。1177 行：
```text
[CLEAN][ERR] C04.06 initrd.img-6.12.118+deb13-amd64: unreviewed embedded boot arguments: etc/cmdline.d/00-btrfs.conf
```
读取器已经走到配置语义检查；不代表所有归档成员的身份检查通过。日志未列出参数正文，亦未记录确切 dracut 包版本。

### 生产者及原因

[dracut 上游 106：90btrfs/module-setup.sh](https://github.com/dracut-ng/dracut/blob/106/modules.d/90btrfs/module-setup.sh) 的 cmdline() 返回前导空格加 `rd.driver.pre=btrfs`，注释说明用于较慢机器的早期驱动加载问题；installkernel() 安装 btrfs 驱动，并将 cmdline() 的输出写入 `etc/cmdline.d/00-btrfs.conf`。这一写入没有 hostonly_cmdline 条件。历史问题：[dracut issue #658](https://github.com/dracutdevs/dracut/issues/658)。Trixie 包清单也列有该模块，但不能仅据包清单确定本次构建的包版本或内容。

由源码推导的预期字节是 `b" rd.driver.pre=btrfs\n"`（一个前导空格、LF 结尾）。这是提前加载文件系统驱动的通用功能参数，不包含设备 UUID、IP、MAC、根设备、认证或实例身份。不能把“禁止固化实例参数”误解为“禁止所有内嵌参数”；hostonly=no 与 hostonly_cmdline=no 并不意味着所有模块都停止生成通用参数。

### 条件式判据（已实现，待实物验收）

对 dracut 镜像中的精确路径 `etc/cmdline.d/00-btrfs.conf`，要求普通单链接文件，内容只包含经确认的原生 Btrfs 预加载参数；优先按实际源码与实物确定的字节精确比较，并核对 dracut 模块清单存在 btrfs。不存在正常 SKIP；若存在且不符合判据则拒绝发布。不改变镜像，不删除该文件，不为全部 rd.driver.pre 或 cmdline.d 放行，不按配方名特判。未来其他驱动或新路径需要独立证据。

反例：附加 root=、ip=、rd.iscsi.password=；换成未知驱动、未知路径、链接、重复或额外参数；缺失对应模块。回归应包括原生正例和这些反例。实现位置 `scripts/rootfs_boot.py:audit_image`，新增测试 `tests/test_rootfs_cleanup.py:BootReaderTest.test_native_btrfs_preload_evidence`。仅精确字节匹配（一个前导空格及末尾 LF）、普通单链接且模块清单包含 btrfs 时通过；不接受任意同类路径或其他驱动。成功时由公共清理器记录镜像名、规则 ID 及精确匹配结论；失败不输出原文。

### 下一步证据

E01 ZIP 已重新检查，确实没有镜像或参数正文。Debian Sources 的 Trixie 源包索引列出 dracut 106-6（[版本索引](https://sources.debian.org/src/dracut/)）；本次无法直接读取该 Debian 版本文件，原生判据仍以上游 106 源码为依据，不能把 106-6 当成 E01 已安装版本。E02 前置修订增加本地 dpkg status 中 dracut、dracut-core、dracut-network 已安装版本的受控 INFO 日志，以及精确匹配后独立的 C04.06-E01 OK 记录。仅在匹配时通过该单项，后续未知对象仍拒绝发布；没有匹配日志不能声称已实物验收。失败时不输出未知正文。版本、模块路径、生成条件或语义变化时重新审查；不把版本号本身作为唯一准入条件。

预期真实证据（示意，非实际结果）：

```text
[CLEAN][T1-POST-BOOT][C04.06][INFO] dracut-core=<实际版本>
[CLEAN][T1-POST-BOOT][C04.06-E01][OK] initrd.img-<版本>: etc/cmdline.d/00-btrfs.conf (exact native Btrfs pre-load; module present)
```

R5 E02 实际结果：workflow.log 463 行专项测试 OK，815–817 行 179 tests / OK（13.551 秒）。build.log 1177–1180：
```text
[CLEAN][T1-POST-BOOT][C04.06][INFO] dracut=106-6
[CLEAN][T1-POST-BOOT][C04.06][INFO] dracut-core=106-6
[CLEAN][T1-POST-BOOT][C04.06][INFO] dracut-network=106-6
[CLEAN][T1-POST-BOOT][C04.06-E01][OK] initrd.img-6.12.118+deb13-amd64: etc/cmdline.d/00-btrfs.conf (exact native Btrfs pre-load; module present)
```
这证明实际文件的类型、链接数、精确字节及模块关联符合判据；不是对生成者真实性的密码学证明，也不是整个镜像验收。后续影像仍被 shadow 检查拒绝。T2/最终 verify 及其他配方的复用验收待完成。

## 5. C08.07-E01 — 两份构建策略精确退出

既有 R2 规则。R4 E01 build.log 1138–1142：旧专属 APT 路径 SKIP、DPKG 和公共 APT 片段均 ACT→OK。依据现有实现，两份文件均先通过固定路径、声明、普通单链接、root:root 权限及字节检查，再删除。两配方策略值不同，仍由同一机制处理；合法持久 APT 配置不在删除范围。此为真实 post-boot 退出证据，尚未验证 mmdebstrap 返回后是否重生。实现 `rootfs-cleanup.py:retire_build_fragments`；正反例见 R2 测试。T2 与 verify 待 R5/R6。

## 6. C06.02-E01 — Ceph 原生配置与目录

R4 E01 build.log 1073–1075：`var/lib/ceph`、`etc/ceph/rbdmap`、`etc/ceph` 均 OK。现有 inspect_tree 对状态目录只接受目录树，对配置仅接受无有效行的文件；据此可确认本次被检查的 rbdmap 没有有效配置，而非已证实逐字节为空，也不能据此认可所有 Ceph 文件。保留目录与合法空/注释配置，拒绝未审查 keyring、连接状态或活跃映射。包版本、确切属主/权限及服务原生 enablement 不在该日志的证实范围。原规则不变；其他配方可复用相同语义，最终产品能力验收仍由配方负责。

## 7. C06.04-E01 — NFS 客户端状态

R4 E01 build.log 1076–1081：sm、sm.bak OK，state OK，etab、rmtab、nfsdcltrack SKIP。现有代码要求 state 若存在则普通单链接、字节为空；这不是所有 NFS 版本的普遍默认结论。保留空文件和目录结构，不允许据此将任何非空 state 自动归零。原规则不变。未来非空状态需调查生产者和运行期语义。

## 8. C01.00-E01 — 镜像生成时序

R4 E01 build.log 769–849：hostname、machine-id、hosts、DNS 及六个 SSH 主机密钥文件在 pre-boot 收敛，原生 IQN KEEP；892–1006 最终 dracut 生成；1014–1024 相关身份已通过 post-boot 检查。证明真实构建的先后关系正确，而不是证明镜像内部已经无旧身份。必须继续执行 C04.06、T2 和最终只读验收；失败应修正生成前的状态或已证实的审查规则，禁止 T2 重建。

## 9. C09.01-E01 — 临时文件与失败取证（待调查）

R4 E01 build.log 1144–1145 记录 T1-post-boot 删除 `tmp/mmdebstrap.apt.conf.*`。目前不能判断这是否仍被 mmdebstrap 后续收尾使用；本轮在镜像审核失败后退出，未到达工具正常返回。已有 schroot 构建通过是相关证据，但不是所有配方的证明。R5/R6 应观察正常返回及工具收尾；若存在消费者依赖，应按最后消费者时序调整公共规则，而不是按配方名豁免。

本轮失败时日志已被 C09 清空，ZIP 中 apt/term.log 与 dpkg.log 为零字节。应考虑在清理之前将必要的非秘密诊断信息复制到 builder 侧日志；针对镜像拒绝对象记录路径、类别、版本及受控判定，禁止打印整份 cmdline 或凭据。现有失败保留机制不能保证 CI 上传完整根目录或镜像。本条不改变清理时序，也未新增取证代码。

## 10. C04.06-E02 — initramfs shadow 原生未初始化凭据标记

**状态：R5 E03 前置修订已实现条件式判据，待测试与真实镜像验收。** R5 E02 的实际 shadow 字段仍未知；同版本 Debian 缺陷记录及原生源码提供依据，不代替本项目实物。

### 实际观察与边界

E02 build.log 809、1037 行：正式 rootfs 的 C03.02 root 密码检查在 pre-boot、post-boot 均 OK。911–947 行记录 dracut 的 systemd-sysusers 模块创建组及 root/系统用户（936 行为 root UID/GID 0）。1180 行 Btrfs 单项验收通过；1181 行：
```text
[CLEAN][ERR] C04.06 initrd.img-6.12.118+deb13-amd64: startup shadow contains usable credential
```
E02 时的 `scripts/rootfs_boot.py:audit_image` 对 shadow 每行要求 9 字段且第二字段匹配 `[!*]+`。该错误同时涵盖字段数异常、空字段、非白名单标记、带锁散列等；错误文本不能证明已经发现可用密码。ZIP 不含 shadow，不能断言实际第二字段为某个值。

### 生产者、原生机制与同版本旁证

- [dracut 106: 60systemd-sysusers/module-setup.sh](https://github.com/dracut-ng/dracut/blob/106/modules.d/60systemd-sysusers/module-setup.sh) 安装 basic.conf 并执行 `systemd-sysusers --root="$initdir"`，在镜像自己的账户数据库中生成账户，不等同于复制正式 rootfs 的 shadow。
- [systemd v257: src/sysusers/sysusers.c](https://github.com/systemd/systemd/blob/v257/src/sysusers/sysusers.c) 新建账户时，若未提供密码凭据，root 使用 PASSWORD_UNPROVISIONED，其他账户使用 PASSWORD_LOCKED_AND_INVALID；如提供凭据则可能写入实际密码数据。因此不能仅凭模块存在推断全部账户安全。
- [Debian Bug #1108404](https://bugs.debian.org/1108404) 针对相同 dracut 106-6，记录生成的 root 密码字段 `!unprovisioned`，并有 Debian stable 实物复现。该报告还指出 emergency shell/early SSH 因 root 锁定受影响；107 的上游改进改变相关模块顺序并处理生成的 (g)shadow。此为旁证，不是本项目 E02 文件正文。
- [shadow(5)](https://manpages.debian.org/bookworm/passwd/shadow.5.en.html) 区分空密码、锁定字段及 crypt 散列。带 ! 前缀的旧散列仍可能保留敏感凭据，不应被母版接受。

### 条件式判据与理由

本轮建议在原有 `[!*]+` 判据之外，**仅**考虑 dracut 镜像 shadow 中的 root 精确标记 `!unprovisioned`，并要求模块清单包含 systemd-sysusers、记录结构合法、无重复账户、所有其他账户继续满足无散列锁定规则。标记不是密码散列；允许它不会自动解锁账户。无需以 rootfs 的 shadow 字节一致作为前提，因为二者有独立生产过程。不要扩大成任意 ! 开头或任意不可识别字符串，也不要允许空密码。正式 rootfs C03.02 的既有约束不变。若启用该条件，须在实际匹配时单独记录 C04.06-E02 正向证据，不输出字段原文或散列。

E03 实现位于 `scripts/rootfs_boot.py:audit_shadow`，由 `audit_image` 在精确路径 etc/shadow 调用。按 LF 分割字节记录（允许末行有或无 LF），拒绝非可打印 ASCII、非九字段、空文件、空行、重复账号；账号采用 ASCII 常规 Linux 名称（字母或下划线起始，随后字母、数字、下划线、点、连字符，可选末尾美元符），七个老化/保留字段仅允许空、十进制数字或 -1。此为保守结构检查，不代表已检查所有账户权限、UID 或老化语义。普通锁定字段仍采用原有 `[!*]+`；仅 root 精确 `!unprovisioned` 且模块清单含 systemd-sysusers 时接受新标记。缺失 shadow 不新增要求。文件必须普通单链接且受配置长度上限约束。

错误仅输出规则 ID、固定文件名、行号（若适用）及固定分类：malformed / empty / unreviewed / exact-unprovisioned outside native root/module scope。既不输出账户名，也不输出密码字段或整行。所有记录均通过后，若实际存在已认可的 root 标记，才生成 C04.06-E02 独立正向证据；普通锁定文件或缺失文件不生成该标记的正向证据。旧错误笼统称为 usable credential，现改为更准确的分类。

新增测试 `tests/test_rootfs_cleanup.py:BootReaderTest.test_native_shadow_unprovisioned_evidence` 覆盖正例、缺失、普通锁定、其他账号/缺模块、空密码、普通与带锁散列、重复账户、异常结构、链接及诊断不泄露；额外验证后续记录失败不会产生误导性正向日志。预期总测试数 180，尚未执行。

预期日志（示意，非实际验收）：

```text
[CLEAN][T1-POST-BOOT][C04.06-E02][OK] initrd.img-<版本>: etc/shadow (native root unprovisioned marker; all records accepted)
```

R5 E03 待补 Run ID 与实际证据。不清理或重写启动镜像，不改变正式 rootfs C03.02，不借此修复原生 emergency shell 问题；该能力是否需要单独修复属于产品决策。系统软件包版本或生成逻辑变化需重审。

## 11. 维护约定

后续每轮先补充实验索引及相关记录；有足够证据并完成评审后，同一规则变更应包含代码、正反例测试、证据记录和必要的上位规范修订。规则成立不等于所有目标已验收，记录覆盖范围与未验证边界。本文不是第二套可执行白名单；规范仍是权威要求，代码实现应与其一致。
