# 验证

本地用例只处理测试数据及回环地址。通过 Python 依赖 PyYAML 运行。若设置 `FELIX_TEST_HYSTERIA`，需要 cryptography 和对应本机平台的官方 Hysteria 二进制，脚本会用临时证书测试 QUIC 认证、禁用、重置和删除。临时证书通过测试 CA 验证。验证日志不会输出账号密码。

```text
python -m unittest discover -s tests -v
```

- Shell 使用 `bash -n`、`shellcheck -x`。PowerShell 使用 `System.Management.Automation.Language.Parser`。通过 Windows 脚本测试五个自定义账户、单独导出和输出目录 ACL。
- 本地用例解析实际渲染的两种 YAML，检查占位符、账号无固定上限、独立凭证、动态撤销、备份和回滚。可用官方 `mihomo -t -d <临时数据目录> -f <临时配置>` 验证客户端格式。
- 用 `git check-ignore -v` 验证 `.env`、`secrets/users-…/users.json`、带密码的 `felix-*.yaml`、证书私钥与归档被忽略，并确认 `.env.example`、模板和 `secrets/.gitkeep` 可跟踪。
- 本地 DNS 只执行预览。测试用例模拟请求边界。服务脚本不得在本地真正部署或访问云控制面。

## V1 本地验证结果

2026-12-08 已通过 ShellCheck、Bash 语法检查、PowerShell 语法检查、Git 忽略检查和 9 项测试。Windows 实际生成五份独立配置及一份单用户配置并检查 NTFS ACL。官方 Hysteria v2.14.0 通过真实回环 TLS 和认证测试。Mihomo v1.19.34 使用校验过的官方 Geo 数据通过 `-t`，首次自动下载 Geo 数据在当前网络上超时。

## Ubuntu 上线验收

1. 核对权威 DNS、VM IPv4、VPC、UFW 和 SSH 密钥。运行 healthcheck 并查看命名空间日志。确认 Let's Encrypt 成功签发。
2. 用 FlClash 从 VM 外验证有效账号，通过实际请求确认 Proxy 与 Direct 规则。
3. 临时新增第六个或更多账号，导出一份并测试。同时保留一个控制账号。执行禁用、重置和删除，确认每次旧凭证都被拒绝、当前其他账号依然可用。最后一个账号被禁用后，检查 UDP 端口已释放，再启用并验证恢复。
4. 在演练实例上注入候选配置和服务重启失败，检查旧数据库和 YAML 恢复。测试备份、恢复、重启后状态一致。升级及换 IP 同样先在演练窗口验证。

## 1.0.1 P0 回归

- `test_acme_rollback.py` 检查普通文件 inode 与权限、内部链接和合成外部链接不被解引用、Linux 归档拒绝链接和 FIFO，以及 I/O 和 ENOSPC 后的可重试回滚。
- `test_identity.py` 验证身份 UID/GID、登录 shell、锁定口令、辅助组、直接 sudo 授权及其它 cgroup 进程拒绝路径。
- `test_probe.py` 使用同一份正式探测代码。设置 `FELIX_TEST_HYSTERIA` 后会运行固定版客户端和服务端，验证有效证书、缺证书、错误 SNI、未信任 CA、端口冲突、撤销和控制账号。只使用隔离的测试证书。
- `test_transactions.py` 需要 Linux。使用真实 POSIX 符号链接、fsync、fork 和 SIGKILL 逐阶段验证门控和恢复。systemd 进程状态在这些单元测试中由文件模拟。
- `ubuntu-lab.sh` 只允许名为 `felixproxy-p0-lab` 的隔离 QEMU 来宾以 root 启动，包含真实 systemd 的缓存证书、账号撤销、SIGKILL 和 ACME 失败场景。先在来宾中准备版本锁定的 Hysteria2 和项目 unit，创建只用于测试的 `fp-lab.example.org` 设置及 `labfirst`、`labcontrol` 账号。以 `seed-trusted-cache` 安装测试 CA 后部署，通过 `revoke-check` 和 `acme-failure` 演练。执行 `crash switched` 后应返回 137，重启来宾并确认代理仍停服，再执行 `sudo felixproxy recover` 和 `healthcheck`。

测试 CA 不得装到真实服务器或其他客户端。隔离测试覆盖系统 CA 信任和真实认证，公开 Let's Encrypt HTTP-01 签发及续期另列为上线条件。
