# CGX SSVEP 使用说明

## Online msTRCA 联动

1. 在 CGX Acquisition 中打开 EEG 的 LSL 输出。使用已有的 `SSVep` 环境启动数字人。

   ```powershell
   conda activate SSVep
   Set-Location 'D:/WorkingFolder/SLAI/DigitalHuman1214/Live_demo'
   python start_avatarforcing.py
   ```

2. 打开 [数字人控制台](http://127.0.0.1:8010/dashboard.html)，连接数字人并进入「选项分屏」。可以用控制台里的分屏页，也可以打开独立分屏窗口。使用旧页面时先刷新。
3. 在另一个终端启动解码器。浏览器与解码器运行在同一台电脑上。切换体验者时，按 Ctrl+C 停止解码器后重新启动，以重置个人模型。

   ```powershell
   conda activate SSVep
   Set-Location 'D:/WorkingFolder/SLAI/DigitalHuman1214'
   python ssvep_online.py --stream-name 'CGX Quick-32r Q32r-0685' --channels O1,Oz,O2,Pz
   ```

诸葛亮等历史角色使用实时语音合成。需要语音时，先启动项目配置的 GPT-SoVITS 服务（默认 `127.0.0.1:9880`）。本机未启动该语音服务时，视频和剧情选择仍可联调。

每轮从闪烁起点跳过 0.14 秒，取 2.5 秒 EEG（500 Hz 时为 1250 点）。窗口结束后先留 0.25 秒给采集软件送样。如果窗口末尾的数据仍未到达，默认最多再等 0.35 秒，可用 `--eeg-wait` 调整。屏幕掉帧、选项状态已改变或数字人正在说话时，现有的试次校验仍然生效。

| 日志 | 判决方式 |
| --- | --- |
| `full` | 完整窗口。Online msTRCA 打分，选项提交成功后可用于在线更新。 |
| `partial` | 缺样本或中间断流。各段独立滤波，按在窗内的原始时间与模板比对，按点数合并得分。 |
| `short` | 所有片段都不足 0.25 秒时，用实际样本做简化的基频匹配。 |
| `fallback` | 无法从 EEG 得分时，为了继续演示，默认提交第一个选项。可用 `--fallback-option 2` 或 `3` 修改。 |

`partial`、`short` 和 `fallback` 都不会更新在线模板。日志会同时显示收到的样本数和参与切分的段数。门限默认关闭，正常窗口和残缺窗口都提交最高分。启用任意一个门限后，低于该门限或没有脑电分数的试次会拒判。以下命令恢复原先的两个门限。

```powershell
python ssvep_online.py --threshold 0.18 --margin 0.15
```

终端输出 `scores`、所选频率和提交结果。`[msTRCA] update=1` 表示系统确认选择后完成了一次在线更新。频率、相位或实测刷新率改变时，模型会重新初始化。若没有看到任何试次，检查选项分屏是否开启 SSVEP、是否恰好显示三个选项，以及解码器是否连接到了该会话。

[online_mstrca.py](online_mstrca.py) 只负责计算分数和更新模型，[ssvep_eeg.py](ssvep_eeg.py) 从 LSL 读取 EEG 并截取窗口，[ssvep_online.py](ssvep_online.py) 负责联动和选择最高分。[分屏计时](Live_demo/web/ssvep-trials.js) 通过 HTTP 传时间和选项映射，数字人服务无需安装 LSL。

## 连续 FBCCA

在项目根目录下使用已安装 `numpy/scipy/requests/pylsl` 的 `livetalking` 环境：

```powershell
conda activate livetalking
Set-Location 'D:/WorkingFolder/SLAI/DigitalHuman1214'
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685"
```

先在 CGX 采集软件开启 EEG LSL 输出。脚本会读取 LSL 元数据里的真实采样率和通道标签，默认选取存在的后枕区通道 `O1/Oz/O2/PO3/POz/PO4/Pz`。如果要手动指定，使用：

```powershell
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685" --channels O1,Oz,O2,Pz
```

默认保留 CGX 采集软件参考。只有确认参考电极后才使用 `--reference 标签1,标签2`。不要把 DSI 示例里的第 10/22 通道和删除 17/18/21 通道直接套到 CGX；CGX 的通道表不同。

处理流程是：完整时间窗 -> 可选参考 -> 50 Hz 陷波 -> 0.5-50 Hz 带通 -> 多通道 FBCCA。FBCCA 子带上限也为 50 Hz。`index=-1` 表示没有通过阈值；日志里的 `reject=score<...` 或 `reject=margin<...` 会说明原因。`quality=high-std O2` 这类提示表示某个通道标准差明显高于其它通道，通常要优先检查电极接触、参考或运动伪迹。

桌面和佩戴对比可以这样做：

```powershell
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685" --duration 60 --csv desk.csv
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685" --duration 10 --csv head_rest.csv
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685" --duration 60 --csv head_stim.csv
```

桌面静止时，理想表现是 `accepted=0`，三个候选频率的 `best_freq_counts` 分布比较散，`score` 接近噪声水平。戴上但不看刺激时，也应大多被拒绝。戴上并注视某个闪烁目标时，对应频率的 `best_freq_counts`、`score` 和 `margin` 应明显上升。

默认三目标刺激频率已经改回 `12.8,11.2,8.8` Hz。dry-run 默认也使用这三个频率；如果页面实际刺激频率另外配置了其它值，必须显式传入：

```powershell
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685" --freqs 12.8,11.2,8.8
```

目前真实日志里桌面或未注视状态的 `score` 大约在 `0.02-0.06`，默认 `--threshold 0.18` 会配合 `--margin` 和 3.5 秒加权投票使用。调试阶段可以调整阈值观察方向，例如：

```powershell
python ssvep.py --dry-run --stream-name "CGX Quick-32r Q32r-0685" --threshold 0.18 --margin 0.25 --vote-duration 3.5
```

正式联动前，先确保 dry-run 下三个目标分别能稳定识别，且桌面和静息状态不容易误触发。正式模式会从后端当前选项读取 `ssvep.frequency` 或 `ssvep_frequency`，并提交真实 `choice_id` 与 `expected_state_version`。

回归测试：

```powershell
python -m unittest test_ssvep -v
```
