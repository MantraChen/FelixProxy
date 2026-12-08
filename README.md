# FelixProxy

English · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

Run a private Hysteria2 proxy on Ubuntu 24.04 with systemd, automatic TLS, and individual accounts. Export a separate FlClash profile for each user.

## Quick start

1. Copy `.env.example` to `.env`. Set `NODE_DOMAIN` to a domain you control and fill in `ACME_EMAIL`.
2. On Windows with PowerShell and Python 3.11+, create the initial accounts and export their profiles.

   ```powershell
   $db = .\scripts\generate-users.ps1 -Usernames alice,ben,chen,dana,emi
   .\client\generate-clients.ps1 -Database $db
   ```

3. Follow the [deployment guide](docs/deployment.md) to configure DNS, open the required ports, and deploy.

Keep `.env`, the user database, and exported profiles private.

[Deployment](docs/deployment.md) · [FlClash](client/README.md) · [Security](docs/security.md) · [Recovery](docs/transaction-recovery.md) (Chinese)
