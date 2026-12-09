# 变更记录

## 1.0.2

- 修复 `felixproxy update` 无法解析小写 `hysteria.release` 的问题，`server/update.sh --apply` 支持同步更新运行时脚本、模板与 sysctl 配置并按事务重建运行配置。
- 将 Hysteria2 下载源更新至 `HyNetworks/hysteria`（保留 SHA-256 严格校验）。
- 服务端模板新增 `masquerade` 反代伪装、`bandwidth` 速率上限（`200 mbps` / `100 mbps`），并补全出站 ACL 的 CGNAT、保留/组播段、NAT64 及云元数据域名拦截。
- 新增 `server/sysctl.conf` 调大 UDP 缓冲区至 16 MB；`native_check()` 改以 `felixproxy` 低权限账号及占位凭据执行；`probe.py` 降权时使用精简环境变量；自动保留最近 10 份备份归档。

## 1.0.1

- FP-01 用官方 Hysteria2 客户端验证回环 QUIC、系统 CA、节点 SNI 和 userpass，将验证纳入 systemd 启动与 CLI 健康检查。
- FP-02、FP-05 加入持久化事务阶段和开机门控，先停旧进程再切换，区分提交、回滚和可重试清理。
- FP-03、FP-07 通过同文件系统重命名恢复 ACME，备份拒绝链接和特殊文件，保留原停服状态和可恢复副本。
- FP-04 拒绝复用未知同名 Linux 用户及组，对已记录服务身份验证权限、目录和进程归属。
- 加入 Windows、POSIX/SIGKILL、可信 TLS 和隔离 Ubuntu systemd 回归用例。

## 1.0.0

- 固定 Hysteria2 v2.14.0 及 amd64、arm64 发布文件校验值。
- 加入动态账号管理、独立客户端导出、事务回滚及备份恢复。
- 加入 GCP 双层防火墙、SSH、DNS 和静态 IPv4 维护文档。
