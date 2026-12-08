# 静态公网 IPv4、GCP VPC 与 Ubuntu UFW

## 绑定静态地址

在 GCP 控制台打开 VPC 网络的 IP 地址页，确认外部 IPv4 的类型为静态、范围为 Regional、区域为 `asia-northeast1`，网络层级与 VM 网卡的 access config 匹配。在 Compute Engine 实例详情编辑其网卡，将外部 IPv4 设置为该地址。用实例详情和 IP 地址页相互核对。节点域名 A 记录使用公网 IPv4，Ubuntu 网卡保留 GCP 分配的内网地址。 [GCP 绑定静态地址](https://docs.cloud.google.com/compute/docs/ip-addresses/configure-static-external-ip-address)

## GCP VPC 防火墙

1. 找到 VM 实际所在的 VPC 和网络接口。给该 VM 加网络标签 `felixproxy`。在该 VPC 创建启用的 Ingress Allow 规则，目标均设为指定目标标签 `felixproxy`，优先级例如 1000，核查组织和 VPC 策略没有与之冲突的更高优先级规则。
2. `felixproxy-ssh` 允许 `tcp:22`，源仅为管理员固定 CIDR 或 IAP 的 `35.235.240.0/20`。IAP 还需要 IAM TCP 转发权限、VM 登录权限及可用的 SSH 身份。先测试 IAP 独立会话。
3. `felixproxy-acme` 允许来自 `0.0.0.0/0` 的 `tcp:80`。`felixproxy-quic` 允许来自 `0.0.0.0/0` 的 `udp:443`。依靠 VPC 的隐含入站拒绝规则拦截其余流量，核查是否仍有旧的 `default-allow-ssh` 或广泛允许内部流量的规则适用。先核实对其他 VM 的影响再收紧共享规则。 [GCP IAP TCP 转发](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding)

## Ubuntu UFW

通过已验证的管理员连接操作。保留当前 SSH 会话，填入实际来源后执行。在 GCP 看见允许规则后，仍需独立设置 VM 内的 UFW。

```bash
sudo apt-get install -y ufw
SSH_SOURCE='35.235.240.0/20'  # IAP 示例。直连时换成真实管理员 CIDR。
sudo ufw allow from "$SSH_SOURCE" to any port 22 proto tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/udp
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw status numbered
sudo ufw enable
sudo ufw status verbose
```

如果已经有广泛允许 SSH 的旧规则，先验证新会话，再按 `sudo ufw status numbered` 的实时编号删除旧规则。保留出站 DNS、HTTPS 和代理所需流量。TCP 80 可能只在挑战期间监听。 [Ubuntu UFW](https://ubuntu.com/server/docs/how-to/security/firewalls/)

## SSH 密钥

Windows 执行 `ssh-keygen -t ed25519` 并设置密钥口令。启用 OS Login 的项目按项目的 OS Login 方式登记个人公钥及 IAM 权限。普通 Linux 用户可把自己的公钥加到 `~/.ssh/authorized_keys`，目录 `0700`、文件 `0600`，所有者为该登录用户。先打开第二条 SSH 会话并确认密钥能登录、sudo 可用，再编辑 `/etc/ssh/sshd_config.d/00-felixproxy.conf`。

```sshconfig
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
```

运行 `sudo sshd -t`，检查 `sudo sshd -T` 的实际值。有 Match 条件时用 `sshd -T -C user=用户名,host=客户端名,addr=客户端IP` 核对。成功后 `sudo systemctl reload ssh`。在关闭现有会话前，用新会话再次验证。 [Ubuntu OpenSSH](https://ubuntu.com/server/docs/service-openssh/)
