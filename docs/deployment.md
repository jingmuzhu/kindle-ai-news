# Windows、Ubuntu 与 Kindle 部署

## Windows 主机

按 [README](../README.md) 建立虚拟环境和配置。Windows 默认使用系统字体目录中的微软雅黑 `msyh.ttc` 和 `msyhbd.ttc`。需要自选字体时，在启动终端设置两个路径。

```powershell
$env:KINDLE_FONT = 'C:\path\to\regular.ttf'
$env:KINDLE_FONT_BOLD = 'C:\path\to\bold.ttf'
```

CMD 用 `set "KINDLE_FONT=C:\path\to\regular.ttf"` 与 `set "KINDLE_FONT_BOLD=C:\path\to\bold.ttf"`。仅允许可信私有网络上的设备访问 TCP 8765。用 `ipconfig` 查找与 Kindle 所在网络对应的 IPv4 地址。

## RK3588S2 与 Ubuntu 24.04

目标设备为 KICKPI K8D，运行 Ubuntu 24.04 ARM64。将发布目录带到开发板后在板上新建虚拟环境，依赖由板端解释器安装。先检查 `uname -m`、`python3 --version`、系统时钟以及新闻源和 DeepSeek 的出口网络。数据库与临时文件放在本机可写文件系统上，以便 SQLite WAL 和原子替换工作。

```bash
sudo apt update
sudo apt install python3-venv fonts-noto-cjk fontconfig
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp -n .env.example .env
cp -n user_profile.example.json user_profile.json
chmod 600 .env user_profile.json
nano .env
fc-list :lang=zh family file
.venv/bin/python -B -X utf8 -m unittest discover -s tests -v
```

在 Ubuntu 24.04 上，默认普通与粗体路径为 `/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc` 和 `/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc`。自定义字体可在启动终端 `export KINDLE_FONT=/path/to/regular.ttf` 和 `export KINDLE_FONT_BOLD=/path/to/bold.ttf`。自定义 TTC 使用其首个字族。字体文件由系统安装。[Ubuntu CJK 字体包文件清单](https://packages.ubuntu.com/noble/all/fonts-noto-cjk/filelist)

板端先跑离线测试及演示，再执行 [单轮验收](operations.md#统一启动停止与每轮验收)。确认可以在浏览器取图后再切换 Kindle 的服务器地址。查看 `ip -br address` 获取局域网地址，可用路由器 DHCP 地址保留维持地址稳定。

## Kindle 与 FBInk

1. 保留已能在 KPW4 上运行的本机自动 Wi-Fi、定时下载及 FBInk 配置。此项目发布的是生成图片并提供 HTTP 的主机端。Kindle 脚本、越狱文件和设备 Wi-Fi 设置由设备本机管理。
2. 在与 Kindle 同一网段的设备打开 `http://主机局域网IP:8765/dashboard.png`。Windows 用 `curl.exe -f http://127.0.0.1:8765/dashboard.png -o NUL` 可检查主机响应，Ubuntu 用 `curl -f http://127.0.0.1:8765/dashboard.png -o /dev/null`。
3. 将 Kindle 现有下载任务中的服务器地址替换为目标主机的地址。使用下载成功的完整 PNG 调用设备原有 FBInk 命令。下载失败时保留上一张可用图片。
4. 检查设备屏幕方向、中文可读性、重连 Wi-Fi 后取图是否恢复，以及跨栏刷新是否符合原设备定时策略。触控失灵时通过现有远程维护入口确认；公网端口转发对局域网显示无用。

Ubuntu 路径和依赖按目标系统准备，实际 RK3588S2 设备、Kindle 和 systemd 服务仍待联调。需要后台服务化时，先验证前台 Ctrl+C 退出、进程账户写权限、网络恢复和重启后的首轮更新。服务化时还需单独处理 SIGTERM 停止行为。
