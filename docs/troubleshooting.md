# 故障排查

- **证书申请卡住**。对比权威 A 记录与 VM 的静态公网 IPv4。确认没有陈旧 AAAA、Cloudflare 使用 DNS Only、两层防火墙允许 TCP 80、没有其他 Web 服务占用端口且 CAA 允许 Let's Encrypt。查 `sudo journalctl --namespace=felixproxy -u felixproxy.service -n 60`。重复失败时先解决原因，避免触发 CA 限流。
- **本机 UDP 443 正常，外部无法连接**。从另一条外部网络试用 FlClash，验证服务器域名、TCP 80 签发结果和两层 UDP 443 规则。家庭网络严重丢包或过滤 UDP 会使连接间歇失败。对比结果后排查链路。
- **账号被拒绝**。用 `sudo felixproxy show NAME` 查看账号状态，确保配置来自当前服务器的导出。重置密码后重发该用户文件。禁用再启用会继续使用原密码，若密码已泄漏，先重置。
- **部署或账号更新失败**。用私有 journal 核对超时发生在证书、启动条件或 QUIC 认证。中断后运行 `sudo felixproxy recover`。若回滚未验证，保留 pending，先修正旧配置无法启动的原因再恢复。若必须保证紧急断开，手动停止服务，修复后重新发起撤销并验收。看到 `COMMITTED CLEANUP_PENDING` 时仅需重试 `sudo felixproxy cleanup`。 [事务恢复](transaction-recovery.md)
- **客户端规则不可用**。确认导入的是该用户文件、运行模式为 Rule、TUN 关闭并已加载 Geo 数据。Steam 下载或游戏仍走代理时，在 FlClash 连接页核对实际域名或进程，再把匹配项放在相应代理规则之前。
