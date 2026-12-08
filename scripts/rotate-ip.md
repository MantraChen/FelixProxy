# DNS 更新辅助工具

IP 申请、解绑、绑定与释放由管理员执行，见 [IP 更换手册](../docs/ip-replacement.md)。

`DNS_PROVIDER=manual` 可配合任何 DNS 控制台。脚本默认只打印计划，完全离线。Linux/macOS 用 `bash scripts/update-dns.sh`，Windows 可用 `python scripts/update_dns.py`，后续参数相同。

```bash
bash scripts/update-dns.sh --env .env --old-ip "$OLD_IP" --new-ip "$NEW_IP"
```

Cloudflare 可在 `.env` 设置 `DNS_PROVIDER=cloudflare`、`CF_ZONE_ID` 和现有 A 记录的 `CF_RECORD_ID`。使用仅作用于该 Zone 的 DNS Edit Token。用 shell 隐藏式输入令牌，脚本从进程环境读取。

```bash
read -rs -p 'CF API token: ' CF_API_TOKEN
echo
export CF_API_TOKEN
bash scripts/update-dns.sh --env .env --old-ip "$OLD_IP" --new-ip "$NEW_IP" --apply
unset CF_API_TOKEN
```

执行需要交互输入域名和新 IP。脚本先读取指定记录并核对旧 IP、域名与记录类型，然后改为新 IP、TTL 300、DNS Only。适用于已存在的单条 A 记录。其余提供商使用各自的控制台。首次部署请在 DNS 控制台创建记录。 [Cloudflare Record PATCH](https://developers.cloudflare.com/api/resources/dns/subresources/records/methods/edit/)
