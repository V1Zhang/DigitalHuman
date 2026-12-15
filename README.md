<<<<<<< HEAD
## Online msTRCA

新版分屏支持 Online msTRCA。启动命令、EEG 通道和判决行为见 [CGX SSVEP 使用说明](SSVEP_USAGE.md)。

## 1. 硬件接线（最简单第一步）

1. 把 **CGX 专属蓝牙 Dongle** 插到电脑 USB 口。设备管理器“通用串行总线控制器”展开，会看到：`USB Serial Converter`，厂商 FTDI，
（检查 COM 端口
- 正常情况：出现 `USB Serial Port (COMxx)`，制造商 FTDI
- 如果这里是空的，只看到通用串行总线控制器里的 USB Serial Converter：右键 `USB Serial Converter` → **属性 → 高级**，勾选 `Load VCP`，确定，拔插 Dongle 一次。）
2. 脑电帽装电池开机，头套 ↔ Dongle 之间是**私有 BLE 无线**，传输原始 32ch EEG + 三轴加速度，采样率固定 500Hz



## 2. 软件链路（Windows，CGX 只支持 Windows 端采集）

```
Quick32r头套【无线BLE】→ USB Dongle → CGX Acquisition软件
        ↓（开启LSL Stream）
LabStreamingLayer（LSL网络流，本机进程间通信，不走网卡）
        ↓
Python脚本（pylsl读取LSL流）
        ↓ 预处理FIR滤波 + 50Hz陷波 + FBCCA SSVEP识别
        ↓ WebSocket
浏览器前端（显卡渲染SSVEP闪烁方块）
```

### 2.1 CGX Acquisition 操作

1. 安装 CGX 官方软件，打开，搜索设备配对头套
2. 看阻抗：O1/Oz/O2 枕区优先绿色
3. 打开 `Start LabStreamingLayer`，开启 LSL 输出，会生成 2 条流：
   - `CGX_Quick32r_EEG`：32 通道 EEG，500Hz
   - `CGX_Quick32r_ACC`：三轴加速度（用来检测头部运动伪迹）
4. 用 LabRecorder（LSL 工具）预览、录制 xdf 文件，确认波形正常。


## 3. Python 端读取 LSL（你的信号处理模块）

环境安装（Windows）

```
pip install pylsl mne mne-lsl scipy numpy websockets
```

Python 脚本做几件事：

1. `pylsl` 创建 inlet，连接`CGX_Quick32r_EEG`流，持续拉取样本
2. 滑动窗口缓存（比如 2s 窗口，1000 个样本，500Hz）
3. 0.5–50Hz 带通、50Hz 陷波；切出枕区通道 O1/Oz/O2/Pz
4. FBCCA 计算，输出目标 ID + 置信度
5. WebSocket 服务，把识别结果推送给浏览器前端

## 4. 前端

浏览器跑 Canvas/WebGL 写 SSVEP 刺激方块，显卡负责渲染画面、维持屏幕垂直同步：

- 用`requestAnimationFrame`绑定显示器 VSync，**保证闪烁频率精准**（不能 setInterval，抖动大）
- 前端同时作为 WebSocket 客户端，接收 Python 后端发来的`target_id`，执行交互选择
- 【可选】软件 marker：前端每次翻转刺激，发送 marker 给 Python，再推 LSL 事件流做时间对齐

> 
> 进阶方案：CGX Wireless StimTrigger 硬件 TTL 触发，marker 直接打进 EEG 数据流，时间同步精度更高

## 5. 两种架构对比（同一台电脑，你的场景）

### ✅推荐：单电脑方案（你现在这台带显卡 PC，全部跑在一台机器）

- Windows 主机：CGX Acquisition（采集 + LSL） + Python 后端（信号处理 SSVEP） + Chrome 浏览器（SSVEP 刺激界面，显卡渲染）
- 优点：最简单，不用第二台电脑，LSL 本机传输延迟低；显卡直接驱动刺激屏幕，VSync 稳定
- 缺点：电脑负载高的时候，CGX 或浏览器卡顿会影响同步，后台尽量关掉无关程序

### 备选：双电脑（可选，不是必须）

采集电脑跑 CGX+LSL；另一台电脑跑 Python + 前端。你现在不需要。

## 6. 分步调试顺序（强烈建议按这个顺序，不要直接全链路跑）

1. 硬件配对：Dongle 插 USB，开机头套，CGX 软件识别到头套，看阻抗、原始 EEG 波形，眨眼看到 EOG 偏转
2. LSL 验证：LabRecorder 看 LSL 流，录制一段 xdf，MNE 打开看脑电，确认采样率 = 500Hz
3. Python 离线：用录制好的 xdf，离线跑 FBCCA，验证算法能不能识别 SSVEP
4. Python 在线 LSL 读取：不打开浏览器，Python 实时读 LSL，控制台打印识别结果，验证在线通路
5. 全闭环：启动 Python WebSocket，打开浏览器前端刺激界面，注视不同闪烁块，看前端交互触发

```python
conda activate livetalking
cd D:\\DigitalHuman1214\\Live_demo
python start_avatarforcing.py
```

http://127.0.0.1:8010/dashboard.html

```python
Set-Location 'D:/WorkingFolder/SLAI/DigitalHuman1214'
python sim.py
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685"
python ssvep.py --stream-name "CGX Quick-32r Q32r-0685" --fallback-after 8 --fallback-index 0
```

=======
## Online msTRCA

新版分屏支持 Online msTRCA。启动命令、EEG 通道和判决行为见 [CGX SSVEP 使用说明](SSVEP_USAGE.md)。

## 1. 硬件接线（最简单第一步）

1. 把 **CGX 专属蓝牙 Dongle** 插到电脑 USB 口。设备管理器“通用串行总线控制器”展开，会看到：`USB Serial Converter`，厂商 FTDI，
（检查 COM 端口
- 正常情况：出现 `USB Serial Port (COMxx)`，制造商 FTDI
- 如果这里是空的，只看到通用串行总线控制器里的 USB Serial Converter：右键 `USB Serial Converter` → **属性 → 高级**，勾选 `Load VCP`，确定，拔插 Dongle 一次。）
2. 脑电帽装电池开机，头套 ↔ Dongle 之间是**私有 BLE 无线**，传输原始 32ch EEG + 三轴加速度，采样率固定 500Hz



## 2. 软件链路（Windows，CGX 只支持 Windows 端采集）

```
Quick32r头套【无线BLE】→ USB Dongle → CGX Acquisition软件
        ↓（开启LSL Stream）
LabStreamingLayer（LSL网络流，本机进程间通信，不走网卡）
        ↓
Python脚本（pylsl读取LSL流）
        ↓ 预处理FIR滤波 + 50Hz陷波 + FBCCA SSVEP识别
        ↓ WebSocket
浏览器前端（显卡渲染SSVEP闪烁方块）
```

### 2.1 CGX Acquisition 操作

1. 安装 CGX 官方软件，打开，搜索设备配对头套
2. 看阻抗：O1/Oz/O2 枕区优先绿色
3. 打开 `Start LabStreamingLayer`，开启 LSL 输出，会生成 2 条流：
   - `CGX_Quick32r_EEG`：32 通道 EEG，500Hz
   - `CGX_Quick32r_ACC`：三轴加速度（用来检测头部运动伪迹）
4. 用 LabRecorder（LSL 工具）预览、录制 xdf 文件，确认波形正常。


## 3. Python 端读取 LSL（你的信号处理模块）

环境安装（Windows）

```
pip install pylsl mne mne-lsl scipy numpy websockets
```

Python 脚本做几件事：

1. `pylsl` 创建 inlet，连接`CGX_Quick32r_EEG`流，持续拉取样本
2. 滑动窗口缓存（比如 2s 窗口，1000 个样本，500Hz）
3. 0.5–50Hz 带通、50Hz 陷波；切出枕区通道 O1/Oz/O2/Pz
4. FBCCA 计算，输出目标 ID + 置信度
5. WebSocket 服务，把识别结果推送给浏览器前端

## 4. 前端

浏览器跑 Canvas/WebGL 写 SSVEP 刺激方块，显卡负责渲染画面、维持屏幕垂直同步：

- 用`requestAnimationFrame`绑定显示器 VSync，**保证闪烁频率精准**（不能 setInterval，抖动大）
- 前端同时作为 WebSocket 客户端，接收 Python 后端发来的`target_id`，执行交互选择
- 【可选】软件 marker：前端每次翻转刺激，发送 marker 给 Python，再推 LSL 事件流做时间对齐

> 
> 进阶方案：CGX Wireless StimTrigger 硬件 TTL 触发，marker 直接打进 EEG 数据流，时间同步精度更高

## 5. 两种架构对比（同一台电脑，你的场景）

### ✅推荐：单电脑方案（你现在这台带显卡 PC，全部跑在一台机器）

- Windows 主机：CGX Acquisition（采集 + LSL） + Python 后端（信号处理 SSVEP） + Chrome 浏览器（SSVEP 刺激界面，显卡渲染）
- 优点：最简单，不用第二台电脑，LSL 本机传输延迟低；显卡直接驱动刺激屏幕，VSync 稳定
- 缺点：电脑负载高的时候，CGX 或浏览器卡顿会影响同步，后台尽量关掉无关程序

### 备选：双电脑（可选，不是必须）

采集电脑跑 CGX+LSL；另一台电脑跑 Python + 前端。你现在不需要。

## 6. 分步调试顺序（强烈建议按这个顺序，不要直接全链路跑）

1. 硬件配对：Dongle 插 USB，开机头套，CGX 软件识别到头套，看阻抗、原始 EEG 波形，眨眼看到 EOG 偏转
2. LSL 验证：LabRecorder 看 LSL 流，录制一段 xdf，MNE 打开看脑电，确认采样率 = 500Hz
3. Python 离线：用录制好的 xdf，离线跑 FBCCA，验证算法能不能识别 SSVEP
4. Python 在线 LSL 读取：不打开浏览器，Python 实时读 LSL，控制台打印识别结果，验证在线通路
5. 全闭环：启动 Python WebSocket，打开浏览器前端刺激界面，注视不同闪烁块，看前端交互触发

```python
conda activate livetalking
Set-Location 'D:/WorkingFolder/SLAI/DigitalHuman1214/Live_demo'
python start_avatarforcing.py
```

http://127.0.0.1:8010/dashboard.html

```python
Set-Location 'D:/WorkingFolder/SLAI/DigitalHuman1214'
python sim.py
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685"
python ssvep.py --stream-name "CGX Quick-32r Q32r-0685" --fallback-after 8 --fallback-index 0
```

>>>>>>> zTGogoing-DigitalHuman1214
