# NodeScope 节点测速台

NodeScope 是一个 Windows 桌面版 Clash/Mihomo 节点测速工具。它逐节点、单连接测试，并实时展示：

- 平均 RTT 与 RTT 标准差
- HTTP 首字节延迟
- 平均下载速度和最大速度
- 250 毫秒采样的每秒速度柱状图
- 累计流量、测试耗时和错误原因

界面采用浅色 Mac 风格圆角控件，并提供 `None`、`Acrylic`、`Mica`、`MicaAlt` 四种窗口材质选择。材质选择会保存在本机偏好中。

桌面背景默认使用内置照片，并叠加与主题匹配的半透明遮罩。可在设置中点击当前背景图路径，更换本地 JPG/PNG/WebP 图片。“主题”菜单支持跟随 Windows、浅色和深色模式。

窗口使用自绘悬浮标题栏，背景照片会延伸覆盖顶部区域，同时保留拖动、最小化、最大化、关闭和边缘缩放操作。

## 直接使用

1. 解压便携包并运行 `NodeScope.exe`。
2. 点击“导入 YAML”，选择 Clash/Mihomo 配置文件；或点击“导入订阅”粘贴 Clash 格式的 HTTP(S) 订阅链接。
3. 也可以直接把单个 `.yaml` 或 `.yml` 文件拖入主窗口。
4. 本地 YAML 成功加载后，下次启动会自动加载同一路径；只保存文件路径，不保存节点内容或订阅链接。
5. 可先在“设置”中修改 Ping 次数、超时、测速时长、流量上限和测试地址。
6. 点击“开始测速”。
7. 默认按 HTTP 延迟升序排列；点击列头可切换排序，或导出 CSV/JSON。

测速时建议暂时关闭 Clash 的 TUN/系统代理，否则测速流量可能被现有代理再次接管，影响真实结果。

## 指标说明

- **延迟 RTT**：通过节点请求 HTTPS `generate_204` 的实际耗时平均值，并启用 Mihomo 统一延迟口径。
- **RTT 标准差**：同一节点多次建连耗时的总体标准差，越低越稳定。
- **HTTP 延迟**：请求测速地址后，收到首个响应字节所需时间。
- **平均速度**：本次下载总字节数除以实际耗时。
- **最大速度**：按 250 毫秒时间窗口统计的最高下载速度。
- **每秒速度**：每 250 毫秒记录一次、以 `MB/s` 表示的下载速度样本。

速度单位显示为 `MB/s`，计算时按 `1 MB = 1,000,000 bytes`。

默认同时测试 3 个节点；每个节点延迟采样 3 次、下载 4 秒、流量上限 32 MB。连续两次延迟失败会提前结束该节点，HTTP 延迟失败不会阻止后续下载测速。多个节点共享本机总带宽，因此速度值应在相同并行数下比较。

## v1 限制

- 只接收 Clash/Mihomo YAML 和返回 Clash YAML 的订阅，不接受 Base64、`ss://`、`vmess://` 等单行订阅。
- 自动忽略“剩余流量”“套餐到期”“官网”等订阅信息伪节点。
- 默认 3 个节点并行、每个节点单连接，可在设置中调整为 1～8 路。
- UDP NAT 类型显示为“未测试”，上传速度不在 v1 范围内。
- HTTP 延迟失败不会阻止后续下载测速；主测速地址失败时会尝试备用测速地址。
- 节点可用性和测速结果受本地宽带、测速地址、节点负载和当前时段影响。

## 隐私与安全

- 订阅链接不会保存；节点凭据只进入临时 Mihomo 配置。
- Mihomo 仅监听随机本地端口，并使用随机 API 密钥。
- 临时配置在正常退出、取消或测试结束后删除。
- 导出结果不包含服务器地址、密码或订阅链接。
- 程序不会修改系统代理、路由表或现有 Clash 配置。

## 内部诊断日志

软件会在 `NodeScopeData/logs/nodescope.log` 写入滚动诊断日志，用于排查桥接、文件选择器、测速核心和异常退出问题。日志会自动脱敏 URL 查询参数与密码、令牌等凭据，不包含节点原始配置。

## 从源码构建

要求：

- Windows x64
- Python 3.12
- 能访问 GitHub 以下载官方 Mihomo（首次构建时）

运行时需要 Microsoft Edge WebView2 Runtime；Windows 11 默认已安装。

在 PowerShell 中运行：

```powershell
cd E:\你的路径\nodescope
.\build.ps1
```

构建脚本会把依赖、临时文件和产物都放在项目目录中，并校验内置 Mihomo 的 SHA-256。产物位于：

```text
dist\NodeScope.exe
release\NodeScope-1.5.5-win-x64.zip
```

运行单元测试：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 项目结构

```text
main.py                    程序入口
nodescope/config_loader.py YAML 与订阅读取
nodescope/mihomo.py        内置核心生命周期和节点切换
nodescope/benchmark.py     延迟与下载测速
nodescope/ui.py            Tkinter 桌面界面
nodescope/exporters.py     CSV/JSON 导出
assets/mihomo.exe          官方 Mihomo 核心
tools/generate_icon.py     生成橙色圆角 N 的多尺寸应用图标
build.ps1                  Windows 便携包构建脚本
tests/                     自动化测试
```

## 许可证

NodeScope 自身代码使用 MIT License。内置 Mihomo 使用 GPL-3.0，详情见发行包中的
`LICENSE-mihomo.txt` 和 `THIRD-PARTY-NOTICES.txt`。
