# Rootfs 公共清理规则证据与演化记录

> **历史记录：** R5 E01–E11 的审计探索保留供追溯。C04.06 已取消，相关准入判据及测试不再是清理器要求；现行规则见 [公共清理规则](rootfs-cleanup-rules.md) 和 [产物观察报告](rootfs-inventory-report.md)。

状态：R7 阶段性收尾，2026-12-01。R5 内容为历史记录，现行构建验收见末节。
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

| R5 E03 vm-dracut-sandbox | a290875 | [46512892257](https://github.com/SiliCAT/rootfs-build/actions/runs/46512892257) | 180 项测试通过；E01、E02 真实镜像单项通过；iSCSI .dracut 标记阻断 |

R4 E01 依据用户提供的 diagnostics ZIP `logs-rootfs-trixie-amd64-vm-dracut-sandbox-46493147461-1.zip`。其中 build.log 为 `work/rootfs-build.EnhA7pcp/build.log`，以下行号按原始文件计数；该 ZIP 不含 initramfs、包版本清单或 artifact-reference.json。不得以此推断镜像实际文件正文或最终产品能力。CI 日志是观察证据，不是源文件或完整镜像的替代品。

R5 E02 依据 diagnostics ZIP `logs-rootfs-trixie-amd64-vm-dracut-sandbox-46498351685-1.zip`，`work/rootfs-build.s6OODwGW/build.log` 1187 行，`workflow.log` 2012 行。ZIP 无 initramfs、shadow 正文及独立产物引用记录；不能从文件路径或计划基线推断完整产物验收。

R5 E03 依据 diagnostics ZIP `logs-rootfs-trixie-amd64-vm-dracut-sandbox-46512892257-1.zip`；build.log 路径 `work/rootfs-build.iiF55RLt/build.log`，1188 行；workflow.log 2014 行。workflow.log 816 行 180 tests / OK（8.816 秒）；build.log 1180–1182 行记录 E01/E02 单项 OK 与下一阻断对象。GitHub Actions run 元数据确认 head_sha=a290875ab4150aa2e871667270df50f0719dc939。

## 3. 规则索引

| ID | 对象 | 状态 |
|---|---|---|
| C04.06-E01 | dracut Btrfs 模块生成的内嵌驱动预加载参数 | 已实现，R5 E02 真实镜像单项验收通过 |
| C04.06-E02 | initramfs shadow 原生未初始化凭据标记 | 已实现，R5 E03 真实镜像单项验收通过 |
| C04.06-E03 | iSCSI nodes/.dracut | 候选，待批量取证与来源调查 |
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

**状态：R5 E03 真实镜像单项验收通过。** R5 E02 的实际 shadow 字段仍未知；同版本 Debian 缺陷记录及原生源码提供依据，不代替本项目实物。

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

R5 E03 build.log 1181 行实际记录：

```text
[CLEAN][T1-POST-BOOT][C04.06-E02][OK] initrd.img-6.12.118+deb13-amd64: etc/shadow (native root unprovisioned marker; all records accepted)
```
180 项测试全部通过。该日志确认本次实际 shadow 文件满足判据，不代表全部账户数据库或整个镜像已验收。不清理或重写启动镜像，不改变正式 rootfs C03.02，不借此修复原生 emergency shell 问题；该能力是否需要单独修复属于产品决策。系统软件包版本或生成逻辑变化需重审。

## 11. C04.06-E03 — iSCSI nodes/.dracut（候选）

R5 E03 build.log 1182 行：
```text
[CLEAN][ERR] C04.06 initrd.img-6.12.118+deb13-amd64: forbidden startup identity/state: var/lib/iscsi/nodes/.dracut
```
现有规则将 iSCSI nodes 下非目录对象拒绝；该日志只能证明路径命中规则，不能证实它是合法占位、空文件或连接状态。E04 不修改此判据；取得类型、长度及链接数后集中调查生产者、内容语义、适用条件，并建立独立正反例。禁止将整个 nodes 目录豁免。

## 12. R5 E04 — 安全批量取证机制

前三轮实验逐项中断导致每发现一个问题就需要重新构建；E04 将**对象政策失败的判定时点与拒绝时点分离**，并不将失败转为警告。实现 `scripts/rootfs_boot.py:BootAuditError, member_finding, audit_image` 和 `scripts/rootfs-cleanup.py:verify_boot_artifacts`。

- 结构/覆盖/授权边界保持 fail-fast：解压失败、CPIO 截断、重复/越界路径、异常祖先、未知镜像、无效模块清单、hostonly/opaque、内核集合不一致及 builder I/O/路径守卫异常。此类失败不能声称已完成批量审查。
- 已安全解析并识别的镜像内，按路径排序逐个审查；每个成员最多记录首个政策问题（包括未知对象、凭据/状态不合格、配置编码错误等），继续其他独立成员。shadow 内部仍为首个记录失败；只有整个 shadow 通过才记录正向证据。未修改任何准入判据，不执行/展开/修改目标文件。
- 每个镜像最多保留 256 条问题，仍检查剩余成员并统计准确总数/省略数；超限仍拒绝，不冒充完整明细。若多个结构安全的镜像存在，政策失败不阻断其余镜像；结构/守卫错误仍立即终止。整个阶段存在任何拒绝则返回 95，禁止发布。
- ISSUE 输出固定分类 UNKNOWN/REJECT、路径、类型、长度、链接数及既有固定理由；路径转义/截断，常见凭据存储与用户 home 动态后缀脱敏（固定 .dracut 名称保留）。不输出正文、内容散列、链接目标或 shadow 字段。路径不是完全匿名化的数据，未知路径本身仍可能含实例名称；不得无差别输出更多内容。
- 独立规则正向 OK 保留，镜像 REJECT 与成功镜像 OK 分开；未全部通过不产生阶段成功标记。

示意（不是实际 E04 结果）：
```text
[CLEAN][T1-POST-BOOT][C04.06][ISSUE] initrd.img-...: UNKNOWN path=etc/example type=regular bytes=12 nlink=1: unreviewed startup objects: etc/example
[CLEAN][T1-POST-BOOT][C04.06][REJECT] initrd.img-...: 1 issue(s), 1 reported, 0 omitted
[CLEAN][ERR] C04.06 rejected 1 image(s): ...
```

新增测试：`test_batch_member_findings_and_independent_positive_evidence`、`test_batch_finding_limit_never_approves_image`、`test_batch_rejections_across_kernel_images`。覆盖多个政策失败、后续正向证据、非 UTF-8、脱敏、结构 fail-fast、数量上限、多镜像及所有最终阶段拒绝、镜像不修改。预期全项目 183 项测试，待真实工作流验证。E04 首轮集中采集完整的已审查范围问题清单，再按对象语义分组进行源码调查，不凭类型/长度直接放行。

## 13. R5 E04 实际批量结果与 E05 集中修订

Run [46514870327](https://github.com/SiliCAT/rootfs-build/actions/runs/46514870327)，commit 130245d，直接读取 job 142187712741 的 2351 行日志。183 tests / OK（9.067s）；dracut 106-6，E01/E02 单项 OK；最终 59 issue(s), 59 reported, 0 omitted，仍拒绝发布。20 个 hook、4 个 udev 规则、1 个 network 文件、15 个单元链接、3 个其他链接、3 个空占位、1 个目录配置、6 个配置文件、5 个账户数据库、1 个 ld.so.cache，共 59。分类按实际路径，不是按配方建立例外。

### E03/E04/E05/E06/E07 条件式判据

- E03：上游 [95iscsi/module-setup.sh 106](https://github.com/dracut-ng/dracut/blob/106/modules.d/95iscsi/module-setup.sh#L283-L285) 明确为 Fedora 34 iscsid 非空 nodes 目录需求创建空 .dracut。E04 实际 regular/0/1。仅精确路径、空文件、单链接、iscsi 模块通过，其他 nodes 仍拒绝。
- E04：上游 [inst_hook 106](https://github.com/dracut-ng/dracut/blob/106/dracut-init.sh#L551) 将源脚本按 hook 类型及优先级复制到 var/lib/dracut/hooks；各 module-setup.sh 给出注册关系，udev/network 也有明确 inst_rules/inst_simple 来源。Debian [dracut-core 文件清单](https://packages.debian.org/trixie/amd64/dracut-core/filelist)、[dracut-network 文件清单](https://packages.debian.org/trixie/all/dracut-network/filelist) 提供实际包路径，包括 Debian 额外 90overlay-root。实现 HOOK_SOURCES/DRACUT_FILES 仅覆盖实际观察到的明确路径、模块、源包、源文件。要求镜像字节、目标 rootfs 源文件、已安装包 md5sums 三方一致；不认可任意 hook、规则或任意包文件。MD5 是本地一致性核对，不是独立密码学可信根。若源包版本/路径/生成变换改变，重新调查。
- E05：systemd-sysusers 账户锁文件、[99fs-lib/module-setup.sh](https://github.com/dracut-ng/dracut/blob/106/modules.d/99fs-lib/module-setup.sh) 的空 fstab 供 fsck 使用。两者实物 regular/0/1。仅固定路径、相应模块、零字节通过。
- E06：上游 [98dracut-systemd](https://github.com/dracut-ng/dracut/blob/106/modules.d/98dracut-systemd/module-setup.sh)、[01systemd-networkd](https://github.com/dracut-ng/dracut/blob/106/modules.d/01systemd-networkd/module-setup.sh)、95iscsi 中 systemctl enable/add-wants 生成链接；固定 link→unit 对应关系，模块存在，镜像目标为普通单链接且与已安装包原始单元一致。conf.d/systemd.conf 由 dracut.sh 生成四个标准目录（E04 169B），只接受精确原文。initrd-release/os-release 固定相对链接与镜像内普通目标；不据此审查整个 release 内容。awk alternative 只接受已知 mawk/gawk 相对链接并校验镜像内包原生目标，拒绝其他链接。未认可任意 wants 目录或任意 unit。
- E07：NFS idmapd、iSCSI iscsid、NSS、ld.so.conf 三项配置来源明确（95nfs/95iscsi/00systemd、dracut-init build_ld_cache；Debian nfs-common/libc-bin/libc6/open-iscsi 文件清单）。仅固定路径、对应模块、原始包 template/md5sums 或 dpkg Conffiles 记录与 rootfs 和镜像一致时通过。不能以 rootfs 同内容作为普遍豁免，定制配置需独立评估。不改写任何配置。
- 以上均为 E05 条件式判据，待真实匹配。剩余 passwd/group/gshadow 及其备份（5 项）与 ld.so.cache（1 项）仍未知拒绝；生成机制独立，需要更完整的账户与缓存结构审查，不做简单匹配或目录豁免。

实现 rootfs_boot.py:NativePackageFiles/audit_native；新增两项测试 test_native_package_objects_are_exact_and_scoped / test_native_config_requires_package_and_root_bytes，覆盖来源篡改、未知路径、空占位异常、模块缺失、链接错误、目标内容错误、conffile 修改及错误消息不泄露。预计 185 项测试，真实 E05 待验证。

## 14. R5 E05 实物结果与 E06 账户历史备份规则

Run [46517809606](https://github.com/SiliCAT/rootfs-build/actions/runs/46517809606)，commit ef2a43458bd9aace1f9dbe1510020cd0cd3d4e4f。直接读取 build job 142198155617 共 2353 行，185 tests / OK（9.722s）。21:34:51 UTC 的 E01–E07 正向日志与 E04 对象列表核对，53 个候选全部匹配；仍有 6 个问题，6 reported、0 omitted，未进入 T2/最终 verify/归档：

| 路径 | 字节 | 类型/链接数 |
|---|---:|---|
| etc/group | 546 | regular/1 |
| etc/group- | 53 | regular/1 |
| etc/gshadow | 394 | regular/1 |
| etc/ld.so.cache | 4603 | regular/1 |
| etc/passwd | 929 | regular/1 |
| etc/passwd- | 73 | regular/1 |

### C04.06-E08 — pre-sysusers 账户备份

E05 实际日志记录 systemd-sysusers 创建 root 和多个 Debian 系统账户，证实镜像账户数据库为独立生成。[systemd v257 sysusers.c](https://github.com/systemd/systemd/blob/v257/src/sysusers/sysusers.c#L943-L964) 在安装新数据库前调用 make_backup 为 group、gshadow、passwd、shadow 生成旧文件备份；[dracut 106 00systemd/module-setup.sh](https://github.com/dracut-ng/dracut/blob/106/modules.d/00systemd/module-setup.sh#L107-L121) 在 systemd-sysusers 前将指定的 rootfs 行复制到镜像 passwd/group。E05 的两个备份为小型普通单链接文件，正文未保存，因此只建立可核验的条件式规则，不推断实际内容已经合格。

精确限定 etc/passwd- 和 etc/group-，要求 systemd、systemd-sysusers 模块均存在。仅允许 00systemd 明确的 passwd 账户 adm/systemd-network、group 的 wheel/adm/utmp/root/systemd-network；结构及唯一性合法，x 占位而非空密码或散列，系统数值 ID（0–999 或 65534），passwd 非 UID/GID 0、非普通用户 home、非登录 shell，group 禁止附加成员且只有 root 可用 GID 0。每条记录必须在正式 rootfs 对应数据库及镜像当前数据库中精确出现一次，同名记录亦必须唯一。该组合并不放行当前数据库，后者仍需独立审查。未匹配对象保留拒绝；不允许 shadow-、gshadow- 或其他备份整体豁免。无正文、账户名、密码字段输出。实现 audit_account_backup，测试 test_native_account_backups_are_scoped_and_credential_free。预计 186 项测试，E06 实物待验证。

其余 passwd/group/gshadow 与 ld.so.cache 尚未形成充分判据，保持未知拒绝。原生账户生成需查明 Debian basic.conf 等软件包定义与动态 UID/GID、账户及成员关系；动态链接缓存由 dracut-init.sh build_ld_cache 调用 ldconfig -r 镜像根生成，需要独立格式和镜像内路径核验，不认可仅凭魔数或大小。E06 先验证两条明确备份规则，不改变配方或任何已有安全规则。

## 15. R5 E06 实物结果与 E07 gshadow 条件式规则

[Run 46535727708](https://github.com/SiliCAT/rootfs-build/actions/runs/46535727708)，dc2d2b69031ebb363c3c9ccd1a5958ce481f5bbf，两个 job 共 2544 行。186 tests / OK (11.382s)。E08 实物通过：group- 4 行、passwd- 1 行；T1-POST-BOOT 仍拒绝 4 项，4 reported、0 omitted：group、gshadow、ld.so.cache、passwd。未通过最终验收。

C04.06-E09：核对 [systemd v257 sysusers.c](https://github.com/systemd/systemd/blob/v257/src/sysusers/sysusers.c#L835-L907)，新 gshadow 记录使用 PASSWORD_LOCKED_AND_INVALID，旧记录可保留，成员由独立机制处理。因此仅接受精确路径、普通单链接、systemd-sysusers 模块、合法唯一四字段记录、非空纯 !/* 锁定标记、无管理员及成员授予。每个组必须在镜像 group 与正式 rootfs group 中各有唯一合法系统组记录、x 占位、无成员、仅 root 可为 GID 0；动态 GID 不要求相等。当前 group 仍独立拒绝，故该判据不能使未知组整体通过。不输出正文或凭据。新增正反例测试，预计 187 项。实际 E07 待验证；若存在原生成员或源组缺失，继续取证而非放宽。passwd/group/cache 继续拒绝。

## 16. R5 E07 实物结果与 E08 安全取证

[Run 46536530781](https://github.com/SiliCAT/rootfs-build/actions/runs/46536530781)，5a4d48fdde70af48c9141cbdb30069eb94e014c4，resolve/build 两个 job 共 2545 行。187 tests / OK (9.839s)。T1-PRE-BOOT 通过，E08 备份规则继续通过（group- 4 行、passwd- 1 行）；T1-POST-BOOT 仍有 4 issue(s), 4 reported, 0 omitted。gshadow 从 UNKNOWN 变为 REJECT，line 11: unreviewed group source；group、passwd、ld.so.cache 仍 UNKNOWN。仅诊断日志归档，未进入最终验收。

E09 的原生来源判据不能凭现有日志判断究竟是镜像或正式 rootfs 的 group 凭据占位、成员列表还是数字字段不符合。systemd v257 sysusers.c 的 putgrent_with_members/putsgent_with_members 区分成员写入，不能假设正式 rootfs 与镜像成员相同。E07 日志明确显示 sysusers 创建原生组，而配方此前存在 sudo 成员修改；这不是实际失败行的归因证据。E08 将原复合检查拆为固定来源标签（image/rootfs）与固定原因分类，仍保留原先全部拒绝条件及首条失败语义，不输出账户名、字段值、成员名或凭据。新增双来源反例测试，预计 188 tests。下一轮按实际分类调查原生组定义和成员授权，禁止直接忽略 rootfs 成员。其他未知对象继续拒绝。

## 17. R5 E08 实物结果与 E09 隔离判据

[Run 46547544751](https://github.com/SiliCAT/rootfs-build/actions/runs/46547544751)，8b3bacf，两个 job 共 2546 行，188 tests / OK (11.899s)，T1-PRE-BOOT 通过，4 issues 全部报告，只有诊断归档。gshadow 明确拒绝 rootfs group source: nonempty membership。两个历史备份仍通过。E08 日志同时记录配方 usermod -a -G sudo 及 sysusers 独立创建 sudo GID 27；尚不能证明失败行就是 sudo。dracut 106 [60systemd-sysusers](https://github.com/dracut-ng/dracut/blob/106/modules.d/60systemd-sysusers/module-setup.sh) 安装 basic.conf 并以 --root="$initdir" 执行；systemd v257 putgrent_with_members/putsgent_with_members 仅合并当前数据库及 sysusers 成员定义，不读取正式 rootfs 的组成员。

仅针对已观察到的 Debian 原生 sudo 固定 GID 27 建立条件式隔离判据：镜像 group 必须精确为 sudo:x:27:，gshadow 仍须锁定且无管理员/成员；正式 rootfs sudo GID 27 的非空成员须为合法唯一名称，每个成员须有唯一七字段 rootfs passwd 记录、x 占位及非系统非零 UID。其他组仍拒绝非空成员，镜像内任何成员仍拒绝。此规则不批准正式系统的权限策略，也不放行当前 group/passwd 文件；不输出成员或凭据。新增正反例，预计 189 tests，真实 E09 待验证。

## E09 实物结果与 E10 定界取证

[Run 46561348574](https://github.com/SiliCAT/rootfs-build/actions/runs/46561348574)，d2f7aabc9f603d8a9c2cd13a57cb833ab3df7470；两个 job 共 2547 行，189 tests / OK (10.189s)。T1-PRE-BOOT 通过，备份规则继续通过，T1-POST-BOOT 4 issue(s), 4 reported, 0 omitted；gshadow 首个拒绝由 line 11 移至 line 22，仍为 rootfs group source: nonempty membership。原生 sudo 判据推进了检查，但不能据此认定整个数据库通过。实际 sysusers 日志显示固定组 users (100)、nogroup (65534) 等；生成日志顺序不是数据库行身份的充分证据。E10 仅在既有成员拒绝分支增加有限公开原生组分类（users/nogroup/adm/systemd-journal/sudo/other），不输出任意名称、成员或凭据，不改变任何放行条件。新增反例验证固定分类和隐私，预计 190 tests。下一轮以实际分类调查 Debian 原生来源；禁止按行号推断后直接放行。其他三个对象仍独立拒绝。仅诊断日志产物。

## 18. 维护约定

后续每轮先补充实验索引及相关记录；有足够证据并完成评审后，同一规则变更应包含代码、正反例测试、证据记录和必要的上位规范修订。规则成立不等于所有目标已验收，记录覆盖范围与未验证边界。本文不是第二套可执行白名单；规范仍是权威要求，代码实现应与其一致。


## R5 E10 实物结果与 E11 原生 users 组隔离

[Run 46572597319](https://github.com/SiliCAT/rootfs-build/actions/runs/46572597319)，HEAD 69c9626a6d95ed2d85e92932982ca0fb7ac521a7，两个 job 共 2548 行；190 tests，10.521s；T1-PRE-BOOT 通过，C04.06 4 issue(s), 4 reported, 0 omitted；仅诊断日志产物。gshadow 第22行明确为 rootfs group source: nonempty membership; native group class=users。日志独立确认 sysusers 创建 users GID 100。上游 [systemd v257 basic.conf.in](https://github.com/systemd/systemd/blob/v257/sysusers.d/basic.conf.in) 明确将 users 定义为普通用户默认组；配方使用 adduser 创建非系统用户。无需推断具体成员身份。E11 仅扩展既有 sudo 隔离判据至精确 users:100，保持镜像无成员、gshadow 无授权且锁定、正式系统成员唯一合法并对应非系统 passwd 记录；其他组仍拒绝。新增同等正反例，预期191 tests。诊断测试改用错误 GID 保持原生分类拒绝覆盖。passwd/group/cache 仍独立拒绝。

## R5 E11 终止与 R6 业务收敛

[Run 46579855694](https://github.com/SiliCAT/rootfs-build/actions/runs/46579855694)，提交 d933c6c97589c7c66de1e9c5a9e64f1a5715938f，191 项测试通过，最终 dracut 生成成功；T1-POST-BOOT 被 C04.06 对 group、gshadow、ld.so.cache、passwd 的四项审计发现阻断。未进入 T2 或归档。该实验并不证明这些原生对象被构建环境污染。

经业务重新定案，57 项历史业务收敛为 33 条清理规则、20 项独立只读观察、2 项归还配方（C08.01/C08.05）、1 项原生 IQN 保留（C04.01）和 1 项取消删除（C06.08）。C04.06 审计取消，不再实施镜像内部准入。2026-12-01 提交 7051cca4016f5cba4b0f8a41b43b0b6577485aa3 完成清理器收敛，删除 rootfs_boot.py，保留操作安全保护、T1/T2、实际清理结果复核及配方原有产品验收。临时目录清理延后至 T2，日志仅清理已知对象。

## R7 阶段性构建验收记录（2026-12-01）

| 配方 | 源码提交 | 实际构建 Run | 自动化测试 | 正式 Artifact ID | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| vm-dracut-sandbox | 7051cca4016f5cba4b0f8a41b43b0b6577485aa3 | [46600637774](https://github.com/SiliCAT/rootfs-build/actions/runs/46600637774) | 174/174 | 15463188906 | 成功 |
| schroot-maintenance | dde413d7b9c2e5d1d2d788b3af7d3c7949465996 | [46601830700](https://github.com/SiliCAT/rootfs-build/actions/runs/46601830700) | 174/174 | 15464935134 | 成功 |
| vm-dracut-incusd | 3bcf9255af068c7e9e3020ea63e4224b5cefdcbc | [46604909483](https://github.com/SiliCAT/rootfs-build/actions/runs/46604909483) | 179/179 | 15464604644 | 成功 |

三个实际构建均通过清理、配方验收、归档、校验、产物上传和诊断记录导出。两个 Dracut 配方使用分段 T1，schroot 使用普通 T1；两个 Dracut 配方的 T2 均清除了 mmdebstrap 收尾重新生成的 APT lists/lock 和 lists/partial。新 Incus 配方实际执行 C06.01 删除 /var/lib/incus，并通过最终复核；保留 Ceph 客户端、rsyslog 和原有启动能力，八个服务 mask 全部通过验收。schroot 导出 232 个安装包、0 个内核；vm-dracut-incusd 导出 309 个安装包及目标内核 6.12.118+deb13-amd64 对应的启动文件。

此次验收为构建及静态产品验收，不等于实际 NFS/NBD Root 启动、Incus 初始化或容器运行、Ceph 挂载等运行期验收。非阻断警告及部分物理网卡固件覆盖缺口保持既有范围。没有为这些警告增加清理业务。

阶段性收尾恢复统一工作流的手动触发及直接 target 参数，保留新目标注册，不修改权限。未迁移的 memini、vm-incusd、vm-sandbox、rpi-incusd 仍使用原有独立清理逻辑。后续分别迁移；产物观察报告单独实施，不作为本阶段合并的前置条件。
