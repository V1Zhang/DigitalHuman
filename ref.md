  1. MATLAB 端取最近 2.5s * 300Hz = 750 个采样点，从 24 通道里做预处理：CAR 重参考、50Hz 陷波、4-90Hz 带通、删除 17/18/21 通道，最后发出 21 x 750 的单精度矩阵。见
     zzzz_test_move_eeg_broadcast.m:59 和 zzzz_test_move_eeg_broadcast.m:126。

  2. Python 端每个棋盘格对应一个闪烁频率，1-9 格分别是：
     12.8, 8.0, 14.4, 9.6, 11.2, 13.6, 15.2, 10.4, 8.8 Hz。见 test2_jingziqi_flicker_only.py:46。

  3. 脑控决策用的是 CCA，不是训练好的机器学习模型。它先为每个频率生成正弦/余弦参考信号，并包含 3 个谐波；然后把收到的 EEG 和每个频率参考信号做 CCA 相关，取相关系数最大的那个频率作为候选格
     子。见 test2_jingziqi_flicker_only.py:180 和 test2_jingziqi_flicker_only.py:194。

  4. 分类时会跳过已经被占用的格子，把它们的相关系数设成 -inf。如果最大相关系数低于 RECOGNITION_THRESHOLD = 0.18，就认为识别失败，返回 0。见 test2_jingziqi_flicker_only.py:69 和
     test2_jingziqi_flicker_only.py:218。

  5. 一个脑控回合里，程序先显示 2 秒提示，然后采集 3.5 秒 EEG；从 2.5 秒后开始，每 0.5 秒取一次最新 EEG 包放进 eeg_queue。每段都单独 CCA 分类。见 test2_jingziqi_flicker_only.py:768。
  6. 最终决策不是简单取最后一次，而是“按相关系数加权投票”：同一个格子的多次识别结果，其相关系数相加；总相关最高的格子就是最终落子。无有效识别结果、投票结果已被占用、或者 EEG 数据异常时，会
     进入 AI 兜底。见 test2_jingziqi_flicker_only.py:816。

  7. AI 兜底是井字棋启发式，不是搜索树：先找自己能赢的位置，再堵对方能赢的位置，然后中心、角、边。见 test2_jingziqi_flicker_only.py:249。
  8. 人类玩家的落子不是 EEG 判断，而是相机图像差分：对每个空格 ROI 计算当前灰度图和基准图的平均差，取差值最大的格子；超过阈值 25 才认为有人落子。见 test2_jingziqi_flicker_only.py:335。

  一个小问题：第 849 行的 avg_corr 计算式分子和分母实际是同一组相关系数之和，所以打印出来会恒等于 1.0，不能代表真实平均相关系数。真实平均应该类似 np.mean(vote_weights[np.array(choice_list)
  == final_num])。我也跑了 python -m py_compile test2_jingziqi_flicker_only.py，当前文件语法能通过。



  所以现在的策略是：
    实现方式是：

  - 保留当前 2.5s 滑动窗口。
  - 每 0.5s 做一次 FBCCA 识别。
  - 在一个“决策回合”里累计 3.5s。
  - 从第 2.5s 开始，把每次窗口结果加入投票。
  - 到 3.5s 时，用这几次结果做 score 加权投票。
  - 如果投票结果满足阈值/margin，就提交；否则继续下一轮或继续累积。

  时间线：

  0.0s - 2.5s   缓冲区装满
  2.5s          识别第 1 次，加入投票
  3.0s          识别第 2 次，复用前 2.0s + 新 0.5s，加入投票
  3.5s          识别第 3 次，复用前 2.0s + 新 0.5s，加入投票并决策

  所以它既能复用前一个窗口的信息，也能做“3.5 秒内多窗口投票”。

  我建议做成这个规则：

  每轮最长 3.5s
  每 0.5s 识别一次
  只累计 accepted=True 的结果
  对每个 index 累加 confidence 或 confidence * margin
  最终最高分必须：
  1. 分数超过最低阈值
  2. 比第二名高出一定比例
  否则不提交，继续下一轮