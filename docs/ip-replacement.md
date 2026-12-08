# 手动更换 GCP 区域静态外部 IPv4

换 IP 会使现有连接中断。更换 IP 不保证解决 IP 封锁、云厂商网段限制或服务商政策问题。操作前手动确认目标项目、当前 VM、旧 IP 资源及 SSH 回退方式。用 IAP 验证独立登录，记录当前 DNS A 值、TTL、网卡名、access config 名和网络层级。保留旧地址资源用于回滚。

## 申请并绑定

下例在管理员终端逐条执行，填写实际值。地区固定为 VM 所在的 `asia-northeast1`，ZONE 以实例详情为准。

```bash
PROJECT='<project-id>'
REGION='asia-northeast1'
ZONE='<instance-zone>'
VM='<instance-name>'
NIC='nic0'
ACCESS='External NAT'
TIER='PREMIUM'  # 按实际网络层级填写
NEW_NAME='<new-address-name>'
OLD_NAME='<old-address-name>'

gcloud compute instances describe "$VM" --zone="$ZONE" --project="$PROJECT" --format='yaml(zone,networkInterfaces)'
gcloud compute addresses describe "$OLD_NAME" --region="$REGION" --project="$PROJECT"
gcloud compute addresses create "$NEW_NAME" --region="$REGION" --network-tier="$TIER" --project="$PROJECT"
gcloud compute addresses describe "$NEW_NAME" --region="$REGION" --project="$PROJECT"
NEW_IP=$(gcloud compute addresses describe "$NEW_NAME" --region="$REGION" --project="$PROJECT" --format='value(address)')
OLD_IP=$(gcloud compute addresses describe "$OLD_NAME" --region="$REGION" --project="$PROJECT" --format='value(address)')
```

确认新地址是区域外部 IPv4、状态为 RESERVED、区域与 VM 匹配、两条地址互异。控制台可使用 VPC IP 地址页预留，再在 VM 网卡的外部 IPv4 处解绑和重新选择。用 CLI 时，经人工确认后依次执行，任一步失败立即停止。新绑定失败时先回绑旧地址。

```bash
[[ -n "$NEW_IP" && -n "$OLD_IP" && "$NEW_IP" != "$OLD_IP" ]] &&
  gcloud compute instances delete-access-config "$VM" --access-config-name="$ACCESS" --network-interface="$NIC" --zone="$ZONE" --project="$PROJECT" &&
  gcloud compute instances add-access-config "$VM" --access-config-name="$ACCESS" --network-interface="$NIC" --address="$NEW_IP" --network-tier="$TIER" --zone="$ZONE" --project="$PROJECT"
gcloud compute instances describe "$VM" --zone="$ZONE" --project="$PROJECT" --format='yaml(networkInterfaces)'
```

## 更新 DNS 并验证

1. 在权威 DNS 管理台将原 A 记录改为新 IP，TTL 300，Cloudflare 用 DNS Only。也可用[带人工确认的 DNS 更新脚本](../scripts/rotate-ip.md)。保持同一域名和 TLS SNI。
2. 用 `dig @权威NS jp01.example.net A +noall +answer` 核对权威解析，再用 `dig jp01.example.net A +noall +answer` 对比递归解析。Windows 用 `Resolve-DnsName jp01.example.net -Type A`。检查是否有意外 AAAA 记录。已有缓存可能等到原 TTL 过期。
3. 经 IAP 执行 `sudo felixproxy healthcheck` 和 `sudo ss -lunp 'sport = :443'`，确认本机 UDP 监听。再从备用外部网络用 FlClash 断开重连，验证认证、TLS 和实际经代理请求。普通 UDP 端口探测无法证明 Hysteria 认证成功。
4. 所有验证通过并度过计划的回滚观察期后，人工确认旧地址处于 RESERVED、未绑定且无需保留。控制台释放旧地址，或逐条执行以下命令。未绑定地址可能计费。

```bash
gcloud compute addresses describe "$OLD_NAME" --region="$REGION" --project="$PROJECT"
gcloud compute addresses delete "$OLD_NAME" --region="$REGION" --project="$PROJECT"
```

## 回滚

保留旧地址时，先用 IAP 核对当前网卡。如果新 IP 已绑上，解除当前 access config，再执行上面的 `add-access-config` 命令，将 `--address` 换成 `"$OLD_IP"`。若 VM 网卡当前无外部 access config，可以直接绑回旧地址。将 A 记录同样改回旧 IP，验证权威 DNS、TTL、健康检查和 FlClash 重连。完成回滚后再决定是否释放新地址。 [GCP 地址分配与解绑](https://docs.cloud.google.com/compute/docs/ip-addresses/configure-static-external-ip-address) · [预留区域静态 IP](https://docs.cloud.google.com/vpc/docs/reserve-static-external-ip-address)
