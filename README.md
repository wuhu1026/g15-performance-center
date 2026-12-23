# G15 性能中心

<p align="center">
  <img src="source/assets/app.png" width="120" alt="app icon">
</p>

<p align="center">
  戴尔 G15 的 AWCC 轻量替代品：直接调用 BIOS 散热接口，恢复 G 键（性能键）与性能模式控制。
  <br>PySide6 自绘界面 · 单文件 exe · 无后台服务 · 支持在线更新
</p>

---

## 这是什么

戴尔 G15 系列（本机验证：**Dell G15 5520**）的「G 模式 / 平衡模式 / 自定义风扇」由 BIOS 散热接口控制，
原本由 Alienware Command Center（AWCC）负责。AWCC 被卸载后，键盘上的 **G 键（性能键）** 就失效了。

本项目直接调用 BIOS 暴露的 WMI 散热接口（`root\WMI` → `AWCCWmiMethodFunction`），
不需要安装驱动或后台服务，也不需要联网，只用一个小窗口把核心功能接管回来。

## 功能

- **三种模式一键切换**：平衡模式 / G 模式（性能全开 + 风扇全速）/ 自定义
- **自定义风扇调速**：CPU、GPU 双风扇滑块，实时写入转速档位
- **实时状态**：CPU / GPU 温度环形仪表 + 风扇转速（RPM），异常自动变色
- **G 键重新可用**：全局热键，按一下切 G 模式、再按一下切回；最小化到托盘也生效，并弹出系统通知
- **高温保护**：CPU ≥ 95°C 或 GPU ≥ 85°C 持续 8 秒自动切 G 模式，恢复 60 秒后切回原模式
- **系统托盘**：图标随模式变色，右键菜单快速切换 / 退出，双击打开主界面
- **显卡直连（只读状态）**：按具体机型识别（戴尔 BIOS `HybridGraphics` 属性 + NVIDIA DDS 状态 + 核显状态），
  面板只显示 **已直连 / 混合 / 读不到** 三种结果之一；状态为「读不到」时不会显示成“未开启”，
  并暂时隐藏切换开关，避免误导。状态明确时仍可切换（BIOS 级需重启；NVIDIA DDS 可用时免重启热切换），
  并提供 NVIDIA 控制面板「管理显示模式」入口
- **设置与在线更新**：顶部导航栏「设置」包含 **检查更新** 与 **更新记录**。启动后自动检查 GitHub Releases，
  发现新版本时在标题栏提示并弹窗展示更新说明，由你选择「立即更新 / 暂不更新」；确认后自动下载新版、
  替换并重启。更新记录弹窗可离线查看所有版本的新增内容与修复
- **开机自启**：优先注册任务计划，失败时自动降级为启动文件夹快捷方式
- **单实例运行**：重复启动会唤起已有窗口；设置自动保存

## 使用方法

1. 下载 `G15性能中心.exe`（或从源码自行构建），放到任意目录。
2. 双击运行，在 UAC 提示中点「是」（访问 BIOS 散热接口需要管理员权限）。
3. 点卡片切换模式；按键盘上的 **G 键**（F9 上方带 G 标的键）可在 G 模式与当前模式间切换。
4. 底部「显卡直连」面板以只读方式显示 **已直连 / 混合 / 读不到**：状态明确时右侧才会出现切换开关
   （BIOS 模式修改后需重启生效，程序会确认并提示重启；混合模式下 NVIDIA DDS 可用时可免重启热切换）；
   显示「读不到」时不显示开关，也不会当作“未开启”。
5. 顶部导航栏点 **设置**：可手动点「检查更新」；发现新版本时会弹出更新说明并让你选择是否更新，
   「更新记录」可查看各版本更新内容。关闭窗口（✕ / 最小化）只缩小到托盘，**退出程序**请点右下角「退出程序」
   或托盘右键菜单。
6. 退出时程序会自动把机器恢复为「平衡模式」，不会留下风扇全速的状态。

更完整的说明（注意事项、卸载方法、发布新版本流程等）见 [`使用说明.txt`](使用说明.txt)。

## 系统要求

- Windows 10 / 11（x64），已在 **Dell G15 5520** 上实机验证
- 管理员权限（每次启动会弹一次 UAC）
- 其他出厂预装 AWCC 的戴尔 G 系列 / Alienware 机型理论上可用，但未逐一测试；
  如果界面提示「硬件连接失败」，说明该机型的 WMI 接口与 G15 5520 不同

## 从源码运行 / 构建

```bash
cd source
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py
```

开发调试参数：

| 参数 | 说明 |
| --- | --- |
| `--preview <目录>` | 离线渲染各模式界面截图（不连接硬件） |
| `--selftest <目录>` | 硬件接口自检，输出 `selftest.txt` 与界面截图 |
| `--minimized` | 启动后直接驻留托盘（开机自启使用） |

重新打包单文件 exe：

```bat
cd source
build_exe.cmd
```

产物输出到上一级目录 `G15性能中心.exe`；构建缓存位于 `.build_tmp\`（可随时删除）。

## 目录结构

```
source/
  app.py            程序入口：参数解析、单实例、启动窗口与托盘
  window.py         主窗口：模式切换、状态刷新、高温保护、托盘、G 键热键
  widgets.py        自绘界面组件（模式卡片、环形仪表、风扇滑块、开关等）
  backend.py        WMI 散热接口封装（模式切换、温度/转速读取、风扇调速）
  worker.py         后台线程：周期采样与 WMI 调用，避免界面卡顿
  display.py        显卡直连：按机型档案识别状态（已直连 / 混合 / 读不到）、BIOS 属性、NVIDIA DDS
  updater.py        版本号、更新记录、GitHub Releases 检查、下载与自替换安装
  autostart.py      开机自启：schtasks → COM → 启动文件夹快捷方式
  icons.py / theme.py   矢量图标、配色与字体
  preview.py        离线界面预览（开发用）
  selftest.py       硬件接口自检（开发用）
  tools/            应用图标生成脚本、WMI 硬件探针
  assets/           app.ico / app.png
  build_exe.cmd     PyInstaller 一键打包脚本
  requirements.txt  依赖清单
使用说明.txt        给最终用户的使用文档
```

## 技术原理

- **散热控制**：`root\WMI` 命名空间下的 `AWCCWmiMethodFunction` 类，通过 WMI 方法调用 BIOS 接口：
  - `Thermal_Information`：读取 CPU / GPU 温度、风扇转速（RPM）与传感器映射
  - `Thermal_Control`：切换散热模式（平衡 `0x97` / G 模式 `0xAB` / 自定义 `0x00`）与风扇档位
  - `GetFanSensors`：枚举风扇传感器
  - 传感器到 CPU / GPU 的对应关系为实测得出（本机：CPU = sensor 1，GPU = sensor 6）
- **G 键**：该键的扫描码映射为虚拟键 `0x80`，通过 `RegisterHotKey` 注册全局热键，
  再用 `QAbstractNativeEventFilter` 捕获 `WM_HOTKEY` 消息，无需键盘钩子
- **界面**：PySide6 + 无边框窗口 + QPainter 全自绘，窗口为 1046×672 固定尺寸，深色玻璃质感
- **显卡直连（只读状态）**：
  - 机型档案：按 `Win32_ComputerSystem` 的厂商 + 型号匹配 `MODEL_PROFILES`（G15 / G16 / Alienware 等），
    选用对应的 BIOS 属性名与 DDS 支持情况
  - 戴尔 BIOS 属性：`root\dcim\sysman\biosattributes` → `EnumerationAttribute` 中的
    `HybridGraphics`（Enabled = 允许混合输出 / Advanced Optimus，Disabled = 固件锁定独显直连）；
    写入通过 `BIOSAttributeInterface.SetAttribute`，重启生效
  - NVIDIA DDS 热切换：`nvcpl.dll` 的 `NvCplApiInit` / `NvCplApiGetInfo(0x17)` /
    `NvCplApiSetSetting(0x332)` / `NvCplApiExecute(0x10000)` / `NvCplApiClose`，
    仅在 BIOS 开启混合输出后可用
  - 只读状态：`describe_state()` 只返回 `已直连 / 混合 / 读不到`；读不到时界面隐藏切换开关
- **在线更新**：
  - 读取 `https://api.github.com/repos/wuhu1026/g15-performance-center/releases/latest`
    （404 时回退 Releases 列表，再回退 Tags），按语义化版本与 `updater.APP_VERSION` 比较
  - 启动 4 秒后自动检查一次，此后每 6 小时一次；设置页可随时手动检查
  - 新版本提示：标题栏「发现新版本」胶囊 + 系统通知 + 弹窗展示 Release 说明，用户选择是否更新；
    「暂不更新」会记住版本，后续自动检查不再打扰（手动检查仍会提示）
  - 自动安装：下载 Release 中的 `.exe` 资源到 `%TEMP%\G15PerformanceCenter_update\`，
    校验大小后由批处理脚本等待旧进程退出 → 备份旧 exe → 替换 → 启动新版
  - 发布新版本时只需：更新 `APP_VERSION` 与 `CHANGELOG` → 重新打包 → 在 GitHub 创建标签形如
    `v1.4.0` 的 Release 并上传新的 `G15性能中心.exe` 作为资源
- **自启**：优先通过 `schtasks /create /xml` 注册登录触发的最高权限任务；被系统策略拦截时
  改用当前用户启动文件夹快捷方式（登录时会请求一次 UAC）
- **单文件打包**：PyInstaller `--onefile --windowed --uac-admin`

## 免责声明

本项目为个人开源工具，与戴尔（Dell）、外星人（Alienware）官方无关。
散热控制会直接修改 BIOS 暴露的设置，请自行评估风险；因使用本软件造成的任何问题由使用者自行承担。

## License

暂未指定开源许可证。
