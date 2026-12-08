# 架构

FlClash 通过节点域名解析东京 VM 的区域静态 IPv4，SNI 使用同一域名。代理流量走 UDP 443，Let's Encrypt 的 HTTP-01 挑战走 TCP 80。系统由 systemd 启动，账号管理只通过 SSH 后的本地 root CLI 完成。

Hysteria2 固定为 v2.14.0。安装脚本从官方 GitHub Release 下载 amd64 或 arm64 二进制，并与仓库内的 SHA-256 固定值比对。固定值取自该发布的 GitHub API assets.digest 字段。更新时先审核新版本及两种架构的摘要，再修改 `server/hysteria.release`。 [官方 Release](https://github.com/HyNetworks/hysteria/releases/tag/app%2Fv2.14.0)

管理员指定小写 ASCII 用户名。凭证由 CSPRNG 生成，每个账号使用独立的 32 字节随机值。初始数量由 Windows 生成器读取 `INITIAL_USERS`。线上账号库采用 JSON，启用的条目被渲染为 Hysteria `auth.userpass`。没有应用层账号数量上限。用户全部禁用时，systemd 停止服务，并在开机时跳过启动。

每份状态包含账号库、部署设置和派生 YAML。管理操作在排他锁内写候选代和事务记录，先停旧进程，再原子替换 `current`。测试证书和临时回环端口只用于候选启动预检查。正式启动由 systemd 的 ExecStartPost 调用固定版客户端，连接本地 UDP 443 并使用系统 CA、节点 SNI 和启用账号完成真实握手，之后才能提交。事务中断时启动门控阻止未经授权的启动。 [事务恢复](transaction-recovery.md) · [Hysteria 服务端配置](https://www.hy2.io/docs/advanced/Full-Server-Config/)

## 未来认证扩展

HTTP authentication 支持集中授权和外部账号库，但引入新的可用性依赖、请求延迟和敏感请求体管理。如有需要，优先考虑私有本机端点和拒绝优先策略。Command authentication 可由本机程序按次查询数据库，省去后台常驻服务，但每次认证会启动进程，上游协议通过命令行参数传入凭证。两种方案都需要另外处理既有会话撤销。V1 使用 userpass。 [官方认证接口](https://www.hy2.io/docs/advanced/Full-Server-Config/#authentication)
