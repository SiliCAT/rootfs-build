# GitHub Actions：amd64 / arm64 rootfs 构建

当前入口是 `.github/workflows/rootfs.yml`，在 Actions 页面显示为 **Build rootfs**。
目前只有手动触发，在同一个 `target` 下拉列表中可选 `amd64-trixie-memini`、
`amd64-trixie-schroot-maintenance`、`amd64-trixie-vm-incusd`、`amd64-trixie-vm-sandbox`
、`amd64-trixie-vm-dracut-sandbox`、`amd64-trixie-vm-dracut-incusd`
和 `arm64-trixie-rpi-incusd`，每次构建一个目标。
统一调用共用构建工作流，不自动推送 Release 或发布环境。

## 在 GitHub 上运行

1. 将代码提交并合入仓库默认分支，使 GitHub 能发现 `workflow_dispatch` 入口。
2. 打开仓库的 **Actions → Build rootfs → Run workflow**。
3. 选择需要构建的分支和目标，启动构建。
4. 在该次运行的 Summary 中查看主产物链接和加工参数，在 Artifacts 中下载产物及日志。

此流程不需要额外的仓库 secret。检出只申请 `contents: read`，使用 Actions 自带的
artifact 上传身份；不将 GitHub token 传入构建容器。

## 文件职责

| 文件 | 职责 |
| --- | --- |
| `.github/workflows/rootfs.yml` | 手动入口、目标选择、同一目标与 ref 的并发控制 |
| `.github/workflows/rootfs-build.yml` | 共用单目标编排、容器启动、上传与诊断 |
| `targets/targets.json` | 目标身份、配方路径、runner、执行方式和 builder 镜像 |
| `scripts/prepare-builder.sh` | 在 Debian builder 内安装并检查构建工具 |
| `scripts/run-target.sh` | 连接目标登记、归档外壳和构建记录导出 |
| `scripts/target.py` | 校验目标、生成包版本与构建信息、导出指定日志 |
| `scripts/artifact-reference.py` | 主产物上传后生成运行摘要和诊断包中的 JSON 回执 |
| `.github/workflows/rootfs-inputs.yml` | 查询可供加工的基础产物，在 Summary 展示候选清单 |
| `recipes/amd64/trixie/memini/recipe.sh` | 独立的设备配方，继续拥有包集、配置和收尾 |
| `recipes/amd64/trixie/schroot-maintenance/recipe.sh` | schroot 离线维护工具环境 |
| `recipes/amd64/trixie/vm-incusd/recipe.sh` | 独立的 Incus/来宾配方，包含仅构建期间生效的裁剪 |
| `recipes/amd64/trixie/vm-sandbox/recipe.sh` | 独立的 Ceph 客户端/来宾配方，保留 Ceph Debian 默认策略 |
| `recipes/amd64/trixie/vm-dracut-sandbox/recipe.sh` | Ceph 客户端与通用 dracut 网络启动 |
| `recipes/amd64/trixie/vm-dracut-incusd/recipe.sh` | Incus、Ceph 客户端与通用 dracut 网络启动 |
| `scripts/rootfs-cleanup.py` | 仅由已迁移配方主动调用的公共清理器 |
| `recipes/arm64/trixie/rpi-incusd/recipe.sh` | 独立的树莓派/ZFS/Incus 配方，不包含实例 ARC 与 subordinate ID 策略 |
| `scripts/raspi-firmware.py` | 验收目标 kernel/initrd 配对及 firmware 副本、DTB 集合 |

目标解析只接受登记的条目，不把输入当脚本、路径或 shell 片段执行。原生执行仅接受
amd64/ubuntu-24.04/linux/amd64 和 arm64/ubuntu-24.04-arm/linux/arm64 两组匹配关系；
其他架构、QEMU 和混搭 runner 会被拒绝。
这不是配方继承系统。

## 构建环境

amd64 使用 `ubuntu-24.04`，arm64 使用 `ubuntu-24.04-arm` 托管 runner，通过 Docker
选择对应平台运行 digest 固定的 Debian Trixie slim 多架构镜像；checkout 和 upload-artifact 也固定到提交 SHA。

容器使用 root、`--privileged` 和 `--init`，以满足 mmdebstrap 的挂载、chroot 和
进程回收需求。仓库只读挂载到 `/work`，本次运行的临时状态目录挂载到 `/build`。
没有挂载 runner 的 `/lib/modules`、`/usr/src` 或 Docker socket。

归档外壳进一步在私有挂载命名空间中执行配方，避免 mmdebstrap 的 `/sys` 或 EFI
子挂载残留到归档环境。配方退出后仍执行父空间的残留挂载检查。这里没有用户命名空间
或 UID 映射变更，root 模式和高 UID 文件所有权保持原有语义。

CPU affinity 限定为 runner 可用 CPU 中的前两个，使依赖 nproc 的 DKMS 构建并行度
受到限制。压缩也使用两个线程。单次构建超时为 120 分钟。

准备脚本先完成 APT 工具安装、CA 更新以及权限检查，接着以真实 root 运行测试，
然后才进入配方。
它使用 Debian 自带的签名 keyring 和正常证书校验，不关闭 TLS 或 APT 签名验证。
构建需要访问 Docker Hub 及其镜像层服务、Debian 的 main/updates/security/backports
软件源，以及 GitHub Actions 的检出和 artifact 服务。

runner 的运行内核仅作为构建环境信息记录。ZFS 的目标版本、headers、模块及 initramfs
由配方在 rootfs 内安装、构建和检查。实际启动、模块加载和设备硬件仍需要单独验收。

## 成功产物

成功 artifact 名包含目标、run ID 和 attempt，默认保留 14 天；内部包括：

```text
rootfs-trixie-amd64-memini.tar.xz
rootfs-trixie-amd64-memini.tar.xz.sha256
rootfs-trixie-amd64-memini.packages.tsv
rootfs-trixie-amd64-memini.build.json
rootfs-trixie-amd64-memini.SHA256SUMS
```

所有基础目标和 br-initrd 加工结果均使用 XZ 压缩的 tar 归档，默认 level 6、CRC64
校验。构建记录的压缩工具版本记录为 `xz`。Actions artifact 的 ZIP 压缩仍关闭，
避免对已经压缩的归档重复压缩。

构建 schroot-maintenance、vm-incusd 或 vm-sandbox 时，文件名中的 `memini` 对应替换为各自名称。配方的 `verify.sh` 会在
归档前自动执行，不需要给共用工作流添加设备专用步骤。
schroot-maintenance 的构建记录中 `target_kernels` 为空，因为该配方使用宿主内核。
两个 vm-dracut 配方还导出每个目标内核的 `vmlinuz-*`、`initrd.img-*` 及 `*.initramfs.txt`，供网络启动使用。
rpi-incusd 对应 `rootfs-trixie-arm64-rpi-incusd` 前缀，同样输出五个文件；
不额外创建启动分区或磁盘镜像。

`packages.tsv` 记录最终安装的包、版本和架构，不包括仅残留配置的已卸载包。
`build.json` 记录源码提交、运行链接、固定 builder、工具版本、目标内核、ZFS 包版本、
产物摘要和构建时间，并明确 `boot_tested: false`。
`SHA256SUMS` 覆盖其余四个基础文件及适用的额外启动文件。下载并展开 Actions artifact 后可执行：

```sh
sha256sum --check rootfs-trixie-amd64-memini.SHA256SUMS
```

只上传已经验证的压缩包及这些记录，不上传 rootfs 目录、并发锁或失败暂存归档。
artifact 的额外压缩关闭，文件元数据保留在 tar 内。解包说明见 [产物接口](artifacts.md)。

固定 builder 不等于整个系统可逐字节复现：目标 APT 源仍会更新。包版本清单用于追溯
实际安装结果；快照软件源和版本冻结可以作为后续独立改进。

## 运行摘要与产物回执

主 rootfs artifact 上传成功后，同一个脚本提供两个出口：

- **运行详情 → Summary**：显示目标、源码提交、run ID、尝试次数、主产物 artifact ID、
  名称、运行和下载链接、归档 SHA-256 及 Actions 产物 digest。基础构建摘要顶部还提供
  可直接复制到 **Transform rootfs → Run workflow** 的 `source_artifact_id`。
  加工入口会自动查询所属 run ID，摘要表格和 JSON 中仍保留完整来源信息。
- **诊断产物中的 `artifact-reference.json`**：保存同样的机器可读信息。文件在诊断 ZIP
  根目录，而不是 rootfs 归档或主产物 ZIP 中；它指向主 rootfs artifact，不指向日志 artifact。

收尾顺序是：导出诊断 → 上传主产物 → 生成摘要与 JSON → 上传诊断包。
artifact ID 由上传 action 返回，生成前会检查它与下载 URL、当前运行及构建记录一致。
回执只读取现有 `.build.json`，不修改已经上传的五个文件，也不增加仓库写权限或网络请求。

JSON 格式版本是 `schema_version: 1`，基础构建使用 `kind: "base"`，主要字段如下：

| 字段 | 含义 |
| --- | --- |
| `repository`、`target`、`source_commit` | 本次运行的仓库、目标 ID 和源码提交 |
| `run_id`、`run_attempt`、`run_url` | 本次运行、尝试次数和运行链接，两个数字字段为整数 |
| `artifact_id`、`artifact_name`、`artifact_url` | 主 rootfs artifact 的 ID、名称和下载链接 |
| `artifact_digest` | 整个 Actions artifact 的 digest，统一为 `sha256:` 加十六进制值 |
| `archive`、`archive_sha256` | artifact 内 `.tar.xz` 文件名及其 SHA-256，后者不含前缀 |

Actions artifact digest 与 `.tar.xz` SHA-256 对应不同对象，不应混用。
回执随诊断包保留 7 天；主产物保留 14 天。

主产物上传失败或跳过时，不生成有效回执，诊断上传仍按原有 `always()` 条件尝试执行。
请确认该次运行整体为 **Success** 后再使用复制的 artifact ID；加工入口会检查来源运行的状态。
生成回执失败会使作业失败，随后仍尝试上传诊断。

## 日志与失败

镜像拉取和资源检查分别保留 pull、disk、memory 日志。容器标准输出会实时写入 Actions
日志，并保存为临时目录中的 `logs/workflow.log`。
无论构建成功或失败，后续步骤都会尝试停止并移除构建容器，随后导出 build.log、
DKMS make.log、APT term.log 和 dpkg.log 中仍存在的文件。不会追随 rootfs 中指向
runner 外部文件的符号链接。导出日志供 runner 读取时，只调整日志副本的权限。

诊断 artifact 单独上传，默认保留 7 天。源码和完整 rootfs 仍留在本次 runner 的临时
目录，作业结束后由 GitHub 回收。超时、强制取消或 runner 故障时，后续步骤和日志上传
不能保证完成；不能把未成功的运行当作已验收产物。

## 验证范围

本地可使用 `actionlint` 检查工作流，使用 ShellCheck 检查 shell 脚本，并运行：

```sh
python3 -m unittest discover -s tests -v
```

测试包括真实微型归档往返、失败/取消、并发、挂载检测、目标校验、包清单和日志导出，
以及回执 CLI、摘要/JSON 一致性、上传输出校验和基础输入与加工输出的区分，
并验证候选分页/筛选/排序、单 ID 解析、API 错误传播和过期来源拒绝。
完整 memini 构建应在具备所需权限与网络信任的 Debian 容器中验证；实际 GitHub 上的
检出、运行和 artifact 上传则以对应的 Actions 运行结果为准。

已有构建产物可使用独立的 [Transform rootfs 工作流](rootfs-transform.md) 进行 br-initrd 加工。
它只需填写指定的 artifact ID，自动解析 run ID，不重新运行本页的基础构建。
也可先运行 **List rootfs inputs**，从 Summary 的候选清单选择。查询仅使用只读权限，
显示已扫描范围内最新的最多 20 个有效候选，不自动替用户选取“最新”输入。
查询与完整验收的范围、分页上限和使用步骤见上述加工工作流文档。
