# Task 005 补充盲评

本次为探索性检索另设 [6 道题、18 对论文](../../research_eval/supplement.json)。一名独立 AI 评审在看不到实现、输出、排序和得分的条件下完成选题与分级。评审知道补充集的用途，也能看到论文标题、公开摘要和公开解读。第一份盲评与这份补充集使用同一评审，论文不重复，判断习惯可能相近。

## 取样和查证

按 arXiv 主编号排除两份排除清单以及第一份盲评涉及的全部论文。取并集后共排除 204 个主编号，换版本也不再选用。余下有 414 个主编号、446 个版本在 `data/arxiv` 逐日元数据与 `library/reports` 公开 Markdown 报告中均可找到。评审从中选择 24 个不同主编号，固定到实际查阅的版本。此处“未用过”的依据限于收到的清单和前次盲评记录。

每篇均阅读摘要，对照同版报告的方法或核心思路，访问 arXiv HTML 原文核对章节，并抽查正文段落。配对表按版本号给出原文章节和可在本地摘要中逐字定位的短语。文末的版本索引列出公开原文链接。公开报告用来辅助理解，不能当作独立复现实验的证据。

## 参照范围

每组只问一个研究问题。给定 `a` 和 `question`，阅读 `b` 能帮助回答这个问题到什么程度？判断依据是双方研究对象、能改变的变量、检验方法和适用条件。分数不代表引用关系或论文质量。每题各有以下三类候选。

| 等级 | 依据 |
| --- | --- |
| 2 | 双方针对同一核心问题，能直接对照方法、结果或关键假设。研究载体可以不同。 |
| 1 | 可借用具体机制、对照或诊断，但缺少回答原问题的关键条件。 |
| 0 | 术语、系统或场景相近，实际干预或评估对象不同，无法检验题中假设。 |

`cross_domain` 是等级 1 中跨任务、技术路线或评测条件的迁移，不加分。配对表按两端编号排序，未按相关性排序。题目有方向性，0 分仅适用于所问问题。未收录的论文保持未判断。题内三对共享同一锚点，比较结果应按 6 道题解读。这套刻意搭配的候选仅能支持局部排序诊断，无法估计全库召回率或读者偏好。若据此选择检索方法或调整参数，应另外保留未见样本验证。

## 版本索引

同一问题下先列锚点，再按编号列候选。

### 只给一次视频示范时，如何让世界动作模型真正利用演示中的交互线索，并验证动作是否随示范改变？

- **锚点** [2612.11911v1](https://arxiv.org/html/2612.11911v1) · Watching the Demo, or Ignoring It? Demonstration-Faithful In-Context Imitation for World Action Models
- [2612.16936v1](https://arxiv.org/html/2612.16936v1) · MIRACLE: A Benchmark for Robot Imitation from Actionless Demonstrations under Embodiment Shift
- [2612.21000v1](https://arxiv.org/html/2612.21000v1) · I-WAM: Data-Efficient In-Context Learning from Human Videos with Supervised Interaction Tokens
- [2612.33436v1](https://arxiv.org/html/2612.33436v1) · Demo2Eval: From a Single Demonstration to Faithful Real-World Robot Policy Evaluation

### 世界动作模型在不保留旧示范的条件下继续学习时，怎样查出生成回放后旧动作失效的原因，并减少遗忘？

- **锚点** [2612.13298v1](https://arxiv.org/html/2612.13298v1) · What Do Continual World Action Models Actually Forget?
- [2612.15177v1](https://arxiv.org/html/2612.15177v1) · Atom-0.5: Continual Pretraining of World Action Models from Human Egocentric and Robot Data
- [2612.29539v1](https://arxiv.org/html/2612.29539v1) · STAGE-WAM: Hierarchical Generative Replay for Continual Robot Learning with World Action Models
- [2612.30528v1](https://arxiv.org/html/2612.30528v1) · ReCo: Reactivating and Consolidating Skill Engrams for Continual Vision-Language-Action Learning

### 给视觉语言动作策略分配有限的比特预算时，怎样根据误差造成的物理后果决定哪些细节要保留更高精度？

- **锚点** [2612.19715v1](https://arxiv.org/html/2612.19715v1) · EASE: Guiding Vision-Language-Action Model Quantization with Execution-Aware Sensitivity
- [2612.13613v1](https://arxiv.org/html/2612.13613v1) · VLA-HIL: Hardware-Aware Closed-Loop Evaluation of VLA Policies on Embedded Platforms
- [2612.34418v1](https://arxiv.org/html/2612.34418v1) · QH Align: Pre-Adaptation Selection of Vision Language Action Models via First-Step Noise-Representation Alignment
- [2612.35054v1](https://arxiv.org/html/2612.35054v1) · Action Error Is Not Consequence: Closed-Loop Memory Allocation for Vision-Language-Action Policies

### 高层智能体不能逐步复核时，怎样在执行中快速发现已发生的异常，并及时交回高层处理？

- **锚点** [2612.24607v1](https://arxiv.org/html/2612.24607v1) · Done or Gone Wrong, at a Glance: An Online Judge for Closed-Loop Embodied Agents
- [2612.12911v1](https://arxiv.org/html/2612.12911v1) · Embodied Veto for Vision-Language-Action Policies: Training-Free Runtime Subtask Selection via Low-Level Trajectory Previews
- [2612.26338v1](https://arxiv.org/html/2612.26338v1) · Fast Monitor, Slow Agent: Learning Phase-Aware Monitors for Robot Code Policies via Dynamically Stratified GRPO
- [2612.30320v1](https://arxiv.org/html/2612.30320v1) · The Evaluator Within: Uncovering Emergent Self-Evaluation in Embodied Models

### 怎样用冻结后的独立测试，分辨具身智能体练习所得的能力能否迁移到未练过的任务或环境？

- **锚点** [2612.25122v1](https://arxiv.org/html/2612.25122v1) · RoboRSIBench: Benchmarking Recursive Self-Improvement in Embodied Agents
- [2612.13404v1](https://arxiv.org/html/2612.13404v1) · PrototypeBench: Real-World Robot Evaluation with Reproducible Scenes, Automated Scene Switching, and Process Understanding
- [2612.17072v2](https://arxiv.org/html/2612.17072v2) · From My Robot to Yours: Turning Local Experience into Transferable Robot Skills
- [2612.37516v1](https://arxiv.org/html/2612.37516v1) · RUA-Arena: Benchmarking Recursive Self-Improvement for Robot-Use Agents

### 人形机器人在真机上出现动力学偏差时，怎样用短日志和预测模型辨识物理参数，进而修正控制？

- **锚点** [2612.29589v1](https://arxiv.org/html/2612.29589v1) · ShadowMimic: Frozen Proprioceptive Dynamics for Humanoid Motion Tracking and Structured Hardware Adaptation
- [2612.16392v1](https://arxiv.org/html/2612.16392v1) · TrackBack: Improving Humanoid Motion Executability via Closed-Loop Execution Feedback
- [2612.17806v1](https://arxiv.org/html/2612.17806v1) · Sim-to-Real Policy Repair using Weight-Space Programming
- [2612.25700v1](https://arxiv.org/html/2612.25700v1) · World-Model-Based System Identification and Adaptive Humanoid Control

## 冻结校验

`research_eval/supplement.json` 的 SHA-256 为 `877b9fa2c01d6d21516ad3e14098fbb423db1cf94fb0d6bd81088d2f4b4d5b17`。
