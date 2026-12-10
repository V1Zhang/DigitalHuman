# CGX SSVEP 使用说明

在 `D:\` 下使用已安装 `numpy/scipy/requests/pylsl` 的 `livetalking` 环境：

```powershell
conda activate livetalking
cd D:\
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
