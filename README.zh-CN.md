# FelixProxy

[English](README.md) · 简体中文 · [日本語](README.ja.md)

在 Ubuntu 24.04 上部署私人 Hysteria2 代理。使用 systemd 和自动 TLS，每位用户都有独立账号与 FlClash 配置。

## 快速开始

1. 将 `.env.example` 复制为 `.env`。把 `NODE_DOMAIN` 设为你控制的域名，并填写 `ACME_EMAIL`。
2. 在装有 Python 3.11 或更新版本的 Windows 上，用 PowerShell 创建初始账号并导出配置。

   ```powershell
   $db = .\scripts\generate-users.ps1 -Usernames alice,ben,chen,dana,emi
   .\client\generate-clients.ps1 -Database $db
   ```

3. 按[部署指南](docs/deployment.md)配置 DNS、防火墙和服务器。

请妥善保管 `.env`、账号库和导出的客户端配置。

[部署](docs/deployment.md) · [FlClash](client/README.md) · [安全](docs/security.md) · [恢复](docs/transaction-recovery.md)
