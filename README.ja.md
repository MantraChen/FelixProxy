# FelixProxy

[English](README.md) · [简体中文](README.zh-CN.md) · 日本語

Ubuntu 24.04 でプライベートな Hysteria2 プロキシを運用できます。systemd と自動 TLS に対応し、ユーザーごとにアカウントと FlClash プロファイルを発行できます。

## クイックスタート

1. `.env.example` を `.env` にコピーします。`NODE_DOMAIN` に自分で管理するドメインを指定し、`ACME_EMAIL` を設定します。
2. Python 3.11 以降を入れた Windows の PowerShell で、初期アカウントを作成し、プロファイルを出力します。

   ```powershell
   $db = .\scripts\generate-users.ps1 -Usernames alice,ben,chen,dana,emi
   .\client\generate-clients.ps1 -Database $db
   ```

3. [デプロイガイド](docs/deployment.md)に沿って、DNS、ファイアウォール、サーバーを設定します。

`.env`、アカウントデータベース、出力したプロファイルは非公開で管理してください。

[デプロイ](docs/deployment.md) · [FlClash](client/README.md) · [セキュリティ](docs/security.md) · [復旧](docs/transaction-recovery.md)（中国語）
