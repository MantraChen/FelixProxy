# 部署

只在网络恢复且管理员准备好 VM 后执行此页。VM 为 Ubuntu 24.04，支持 amd64 与 arm64。先准备[静态 IPv4、SSH 和两层防火墙](firewall.md)。将 `NODE_DOMAIN` 设置为你控制的域名，并在权威 DNS 创建指向静态 IP 的 A 记录，TTL 300。`jp01.example.net` 仅作示例。Cloudflare 选择 DNS Only。移除错误的同名 AAAA 记录。确认公网和权威解析后再启动 ACME。

1. 在 Windows 按 [README](../README.md) 生成初始数据库与客户端配置。填写 `.env` 的节点域名及联系人邮箱。通过 SSH/SCP 或 IAP 复制工程文件到 VM 的私有目录，例如 `~/FelixProxy`，仅上传需要的 `.env` 和引导数据库。创建私有目标目录后，把数据库放到 `~/FelixProxy/secrets/users.json`，限制目录 `0700` 和文件 `0600`。如以 Git 获取工程，通过 SSH 单独传输引导文件。
2. 在 VM 上以管理员身份运行以下命令。准备阶段校验固定的二进制，创建并记录独立的低权限服务身份。首次安装遇到未知的同名用户、组或 ACME 目录时会停止，请先核对归属。部署阶段启动服务，并以正式域名的 SNI、系统 CA 和用户凭证验证回环 QUIC。

```bash
cd ~/FelixProxy
sudo apt-get update
sudo apt-get install -y ca-certificates curl openssl iproute2 util-linux python3 python3-yaml
sudo bash server/install.sh --prepare
sudo bash server/deploy.sh --apply .env secrets/users.json
sudo bash scripts/healthcheck.sh
```

3. 用另一条网络的 FlClash 导入一个用户的配置，确认 TLS 校验、认证及代理出口。逐个确认独立配置可用。成功后可删除 VM 登录用户目录内的引导数据库。再次运行部署脚本会沿用线上账号数据库。域名迁移需要安排维护窗口，备份后使用新配置重新引导，详见下文。
4. 日常在 VM 使用 `sudo felixproxy list`、`show NAME`、`add NAME`、`disable NAME`、`enable NAME`、`delete NAME`、`reset-password NAME` 和 `export NAME`。导出文件存于 `/etc/felixproxy/export-*/`。用 sudo 将文件复制到管理员专用 `0700` 目录，文件授予该管理员 `0600`，以 SCP 拉取后移除临时副本。
5. 升级时先审核 pinned release，执行 `sudo bash server/update.sh --apply`。脚本自动备份，原生检查候选程序并切换，启动失败会尝试恢复旧版。卸载使用 `sudo bash server/uninstall.sh --remove-service`，私有状态保留。安装状态部分写入后失败时，检查提示和已存在的文件，确认其归属后再修复。

## 备份与恢复

```bash
sudo bash scripts/backup.sh
sudo bash scripts/restore.sh --apply /path/to/felixproxy-backup.tar.gz
```

备份输出位于 `/etc/felixproxy/backups/`。在新 VM 上先以归档对应的工程版本执行 `install.sh --prepare`，再恢复。恢复会自动备份当前状态，校验归档内账号与派生配置的一致性，并将 ACME 状态与账号一起切换。如果 VM 已变更，先核对 DNS 和对外端口。恢复后用实际客户端验收。

恢复到已有部署时，保持原先的启动或停服状态。读到 `COMMITTED CLEANUP_PENDING` 时，配置已经提交，可用 `sudo felixproxy cleanup` 重试清理。启动被事务门控跳过时用 `sudo felixproxy recover` 处理。`update.sh` 只更新 Hysteria 二进制和发布记录。迁移 1.0.0 时先备份，使用新实例的引导入口导入审核后的账号库和部署设置，重新签发证书。旧归档的 unit 与此版本不同，直接恢复会被拒绝。 [事务恢复](transaction-recovery.md)

修改域名时，在保留旧域名可用的维护窗口中，先用 `sudo felixproxy backup` 归档，并把当前 `users.json` 安全复制到准备好的新主机或新的干净安装。使用相同账号库与新的 `.env` 引导，确认新域名 A 记录后签发证书，再为每人重新导出。日常更换同一 VM 的公网 IP 不需要迁移域名或改客户端配置。
