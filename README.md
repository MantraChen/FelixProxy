# FelixProxy V1

东京 Ubuntu 24.04 上的私人 Hysteria2 服务。示例服务域名为 `jp01.example.net`，部署时请使用自己控制的域名。使用 UDP 443、Let's Encrypt HTTP-01、systemd 和独立账号。默认创建 5 个账号，部署后可按需增减。FlClash 使用独立 Mihomo 配置，默认为 Rule 模式，TUN 关闭。

## Windows 本地准备

在 PowerShell 中进入此目录。需要 Python 3.11 或更新版本，以及支持 ACL 的 NTFS 工作盘。

```powershell
Copy-Item .env.example .env
# 在 .env 填写实际 NODE_DOMAIN 与 ACME_EMAIL，INITIAL_USERS 默认是 5。
$db = .\scripts\generate-users.ps1 -Usernames alice,bo,chen,dana,eli
.\client\generate-clients.ps1 -Database $db
# 单独生成一份
.\client\generate-clients.ps1 -Database $db -User alice
```

把示例用户名换成实际名字。脚本输出文件路径，数据库和配置保存在各自的私有 `secrets/` 子目录。每次生成初始数据库都会产生新凭证。部署后以 VM 上的数据库为准，保管好本地引导副本或在部署确认后删除。

## 网络恢复后

需要 VM 的项目 ID、实例名、可用区、静态公网 IPv4、SSH 登录账户或 IAP 权限、管理员来源 CIDR、DNS 修改权限和 ACME 联系邮箱。先按[防火墙](docs/firewall.md)配置 SSH、VPC 和 UFW，再为实际 NODE_DOMAIN 创建 DNS Only 的 A 记录，等解析生效后按[部署手册](docs/deployment.md)上传工程与引导数据、安装和验收。

## 部署后管理

通过 SSH 进入 VM，以 sudo 使用 CLI。

```bash
sudo felixproxy list
sudo felixproxy show alice
sudo felixproxy add mei
sudo felixproxy export mei
sudo felixproxy disable alice
sudo felixproxy enable alice
sudo felixproxy reset-password alice
sudo felixproxy delete alice
```

`export` 返回单份配置的私有路径。密码重置后重新导出该用户配置。禁用最后一个账号会停止代理，启用账号会启动代理。成功变更时旧连接会随重启断开。管理操作、备份恢复及客户端交付见[部署手册](docs/deployment.md)。

- [架构和认证方案](docs/architecture.md)
- [安全和备份](docs/security.md)
- [静态 IP 更换及回滚](docs/ip-replacement.md)
- [FlClash 导入与分流](client/README.md)
- [常见故障](docs/troubleshooting.md)
- [事务中断、回滚与清理](docs/transaction-recovery.md)
- [本地与上线验收](tests/README.md)
