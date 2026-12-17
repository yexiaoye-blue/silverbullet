# SilverBullet 稳定版自动更新

发布分支为 `ci/auto-release`。保持它是 fork 的默认分支，才能运行定时和手动工作流。分支根目录的应用源码是定制基线快照。每次发布使用官方稳定版的精确提交和 `automation/patches/` 中按文件名排序的补丁。查看当前实际运行代码时，以发布附件 `release.json` 的 source、revision 和 tree 为准。main、功能分支及生产笔记均不参与同步。

## 构建

[构建工作流](https://github.com/yexiaoye-blue/silverbullet/actions/workflows/stable.yml) 每 6 小时检查一次，也支持 Run workflow。首次发布从官方 3.0.1 开始。跳过已完整发布的版本，拒绝覆盖移动过的标签和发布降级版本。构建阶段只读，测试搜索组件、远程向量接口、管理界面和 amd64 Slim 容器。独立的发布任务推送 GHCR 标签和 latest，并将相同镜像的压缩包和校验信息上传 GitHub Release。服务器只按精确版本安装。

新上游与补丁冲突时，构建会失败并创建去重的 Issue。修订补丁后，在干净的对应官方版本上用 `git apply --check` 验证。要重发已发布的同版上游，在 `automation/plan.py` 中递增 REV。先运行 `python3 -B -m unittest discover -s automation` 和 `actionlint`。不覆盖旧 Release。处理完告警后关闭相应 Issue，以便后续失败时重新通知。

上游仓库的 release 事件不会直接触发 fork 的工作流。已预留 `repository_dispatch` 类型 `upstream-stable`，收到事件后仍从官方仓库核对稳定版，忽略事件中的版本和镜像地址。当前没有配置上游事件转发，保留 GitHub 侧定时检查。

GitHub 定时任务可能延迟。公开仓库长时间没有活动会导致定时任务停用。请保留仓库的 Actions 和 Issues，并在停用后重新启用定时工作流。

## 自动部署

发布成功后，Actions 通过[受限 SSH 推送工作流](https://github.com/yexiaoye-blue/silverbullet/actions/workflows/deploy-ssh.yml)将已校验的镜像包传给服务器上的 `auto/receive.py`。北京机上已移除拉取定时器及对应的 systemd 服务，防止两套更新任务同时运行。两个入口共用文件锁、语义预检和切换回滚逻辑。相同版本再次送达时只验证，不重启服务。

推送失败后可在推送工作流中手动运行，选择 `ci/auto-release` 分支。补丁更新留空 approve。跨主次版本时，先审核迁移说明，再填入最新发布的完整标签。上游版本不变时，构建工作流会跳过发布和推送。

部署环境 `silverbullet-ssh` 仅允许发布分支使用，密钥分别为 SB_PUSH_KEY、SB_HOST_KEY、SB_PUSH_TARGET。服务器只允许专用公钥调用受限接收命令。维护人员应将部署分支写权限和镜像推送密钥视为生产发布权限。

## 服务器约定

在运行现有 Compose 的普通 Docker 用户下安装。将 `deploy/` 内文件复制到项目下的 `auto/`，仅在改用定时拉取时运行 `bash auto/install.sh`，该脚本会安装 systemd 单元并启用定时器。服务使用现有的 `compose.yaml`、`data/`、TEI 内网和密钥文件。升级脚本只更改单个 silverbullet 服务的 image 行。它只识别原始部署的 3.0.1 定制镜像以及本仓库的版本化镜像，并要求应用端口绑定 127.0.0.1。修改部署脚本后需要重新同步到服务器。

启用定时拉取后，定时器每小时第 12 和 42 分钟检查，附加最多 120 秒随机延迟。只自动更新当前主次版本系列的补丁及打包修订。若最新版本已跨系列，暂停自动更新，等待按准确标签批准。审批只针对当前最新标签。主次版本升级前应另行审核官方迁移说明和数据兼容性。TEI 的版本独立管理。

手动或定时拉取时优先按摘要拉取 GHCR，无法匿名拉取或超时时验证 GitHub Release 中的镜像包。大文件优先使用官方资产 API 分段续传，临时分段按摘要隔离，必要时改用完整下载链接。校验 GitHub 资产 SHA-256、元数据、架构和来源标签。服务器无需 GitHub 写入权限。候选容器只挂载临时数据，接入同一个 TEI 服务，验证中文语义检索和关键词对照。通过后短暂停止旧实例，备份数据与 Compose，启动新版本，核对镜像、服务版本和索引就绪。失败则恢复旧配置和镜像。切换中断时下次运行先恢复。保留最近三个历史发布镜像和七份由该脚本生成的备份。手工制作的备份不参与清理。

## 操作

在服务器的 SilverBullet Compose 项目根目录检查推送结果。

```bash
docker compose ps silverbullet
cat auto/state/installed.json
```

下列命令仅用于主动切回备用拉取方案且已安装 systemd 单元的环境。

```bash
systemctl list-timers silverbullet-update.timer
sudo systemctl start silverbullet-update.service
sudo journalctl -u silverbullet-update.service -n 60 --no-pager
python3 -B auto/update.py --check
```

预检只对可升级版本执行。若日志显示 approval，审核通过后用实际版本替换下方示例。

```bash
python3 -B auto/update.py --approve 3.1.0-tei.1
```

[部署巡检](https://github.com/yexiaoye-blue/silverbullet/actions/workflows/watch-deploy.yml) 通过 Secret `SILVERBULLET_PROBE_URL` 读取公开的 /.instance 版本。检测到服务不可访问或同系列发布超过两小时仍未上线时，创建去重 Issue。巡检不持有服务器登录凭据。详细错误只保存在服务器日志。

### 回滚

自动回滚只还原镜像和 Compose，避免覆盖切换后用户写入的数据。若需手动回滚，先暂停发布及推送工作流，停用已开启的拉取定时器，确认正在运行的更新已结束。在 `auto/state/backup-*/` 中核对备份时间、校验值及版本，备份当前状态后还原选定的 compose.yaml，执行 `docker compose up -d --pull never --wait silverbullet` 并复核搜索。若应用迁移了数据，单独评估是否需要停机恢复 data.tar.gz。备份包含账号、会话和笔记，务必限制权限。修复问题后恢复原部署方式。使用 SSH 推送时保持拉取定时器关闭。

`python3 -B auto/drill.py` 使用隔离的 Compose 项目和临时数据测试切换失败与回滚。它要求现有的单服务布局、独立的 embedding-internal 网络和相邻的 TEI 目录。
