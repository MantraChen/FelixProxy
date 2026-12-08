# FlClash

把自己的 `felix-用户名.yaml` 作为本地配置导入 FlClash，选择 Rule 模式，保持 TUN 关闭。若应用需要走代理，启用 FlClash 系统代理或将应用指向本机 `127.0.0.1:7890`。本地端口冲突时修改该文件的 `mixed-port` 并重新导入。

`PROXY` 手选组默认选择 FelixProxy-JP。节点不可用时可切换到 DIRECT，此时分到该组的流量将直接访问。恢复后手动切回。

优先匹配局域网、Steam 下载域名，随后匹配 Steam 商店及国际站点。模板将匹配到的游戏进程、中国大陆域名和 IP 直连，其余使用 PROXY。Steam 域名覆盖常见 SteamPipe、Valve 和部分地区下载 CDN，游戏进程规则仅覆盖列出的应用。可按实际连接日志补充具体 CDN 域名或进程名。TUN 关闭时，未使用系统代理的游戏一般经操作系统直连，FlClash 无法识别这些连接。

GeoSite 与 GeoIP 依赖 MetaCubeX 数据。首次启动可能需要下载数据，若当前网络阻断 GitHub，从项目官方发布页安全下载对应的 `geosite.dat` 与 `geoip.dat` 并按当前 FlClash 核心数据目录放置后重试。 [Mihomo 规则](https://wiki.metacubex.one/en/config/rules/) · [Hysteria2 节点](https://wiki.metacubex.one/en/config/proxies/hysteria2/) · [Geo 数据](https://github.com/MetaCubeX/meta-rules-dat/releases) · [Steam 域名参考](https://github.com/v2fly/domain-list-community/blob/master/data/steam)
