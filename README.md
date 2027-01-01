[![FisherLab · 一条政策，如何穿过一座城市？](docs/assets/cover.png)](https://accident-master.github.io/FisherLab/)

<p align="center">
  <a href="https://accident-master.github.io/FisherLab/#replay"><b>回放千人实验</b></a>　 · 　
  <a href="https://accident-master.github.io/FisherLab/#lab">界面导览</a>　 · 　
  <a href="#快速开始">快速开始</a>　 · 　
  <a href="https://github.com/Accident-Master/FisherLab/archive/refs/heads/main.zip">下载源码</a>　 · 　
  <a href="https://github.com/Accident-Master/FisherLab/issues">反馈问题</a>
</p>

## FisherLab 3.4

FisherLab 是在本机运行的计算社会科学实验室。你可以创建一座虚拟城市，发布官方通告，观察信息如何在人际网络里传播。沿着每条消息，能看到一个人何时获知、向谁提问、是否行动，也能回到当时的情境做访谈。

**离线即可开始。** 规则模拟无需密钥。线上演示只回放已有结果，完整实验在本机运行。需要模型参与时，可选择 DeepSeek、千问、GLM 或兼容接口。

## 每月省 4 元，值得办一张月票吗？

在这次模拟里，市内公交月票每月 100 元，不限次数，自愿办理。第 3 轮，官方通告直接送到 200 位居民手中。接下来的两轮里，出现了这样一段对话。

> **徐知夏 · 第 4 轮 · 公开发言**
>
> 月票每月100元，我平时不怎么坐公交，算下来不划算，暂时不办。想办的邻居可以先算算自己每月坐几次，再决定。

> **郑凯文 · 第 5 轮 · 回复徐知夏**
>
> 我算了下，每月坐52次，原支出104元，月票100元，省得不多。手续要是麻烦，我也先观望。

[![第 5 轮社区传播网络及郑凯文的模拟回复，897 人获知，175 人已行动](docs/assets/network.png)](https://accident-master.github.io/FisherLab/#replay)

*应用实拍 · 第 5 轮，左侧展开一个社区，右侧按郑凯文筛选。两条发言均为合成居民的模型输出原文。*

第 5 轮，**897 人获知，175 人完成行动**。第 9 轮起，获知人数停在 999 人，完成行动的人数仍从 575 增至 794。消息已经传到，并不意味着居民会马上办理。办理容量也会影响完成时间。

[![模拟结果，至第 12 轮累计 999 人获知、901 人参与讨论、794 人完成行动](docs/assets/timeline.svg)](https://accident-master.github.io/FisherLab/#replay)

[打开千人回放](https://accident-master.github.io/FisherLab/#replay)　·　[查看回放数据](docs/sample.js)　·　[核对图表代码](tools/showcase.py)

试着从第 9 轮播放到第 12 轮。切到「获知路径」，覆盖人数一直是 999 人。切回「办理进度」，这三轮又有 219 人办妥月票。「讨论动态」还可以区分当轮首次发言和再次发言。切换视图时，每位居民的位置保持不变。

<details>
<summary><b>实验参数、运行记录与解释边界</b></summary>

| 项目 | 本次运行 |
| --- | --- |
| 人口与网络 | 透明合成基线，1,000 人，8 个社区，种子 42，自然观察，12 轮 |
| 政策时点 | 第 1、2 轮为发布前，第 3 轮直接触达 20%，随后按实际收件记录首次获知 |
| 均衡混合 | 每轮 40 个 DeepSeek Flash 决策席位，核心、动态、轮换配额为 50%、30%、20%。其余 960 人按规则演化 |
| 运行回执 | 480 个模型决策全部通过校验，未使用规则补齐。共 504 次请求，其中 24 次输出校验失败。第 8 轮补充了最多引用 3 条来信的提示，断点续跑并保留此前已验证决策 |
| 用量 | 523,294 输入、39,632 输出 token。应用估算约 ¥1.02，以服务商账单为准，重跑费用可能不同 |
| 统计口径 | 200 人直接获知，799 人经其他居民首次获知。讨论人数按向居民发送政策消息的人去重，不含仅向机构咨询。完成行动按每轮状态统计 |

这一次模拟不能代表现实居民的态度或政策效果。种子可固定人口与部分随机过程，在线模型重跑可能给出不同答案。回放数据只保留合成居民编号、首次获知路径、当轮发言者编号、办理状态变化和逐轮统计。私有实验库、凭证和个人记忆不随仓库发布。

</details>

## 从实验设计到研究复盘

| 在实验室里 | 可以回答的问题 |
| --- | --- |
| **建立社会** | 换一种人口结构、网络或首轮触达比例，传播会怎样变化？支持规则、均衡混合及全员模型决策。 |
| **观察传播** | 谁先听说，消息从哪里来？按轮截取网络，区分公开发言、定向回复、实际收件和沉默。 |
| **问卷与访谈** | 同样听到通告，居民为什么做出不同选择？可按当时可见信息做快照访谈，实时访谈记录为研究者干预。 |
| **分析与导出** | 获知、讨论、行动是否同步？导出个人时序面板，按需接入本机 Stata，检查动态估计和不确定性。 |

| 设置千人实验 | 选择访谈对象 | 核对传播与逐轮指标 |
| :---: | :---: | :---: |
| [![按案例参数重现的配置页](docs/assets/home.png)](docs/assets/home.png) | [![第 12 轮访谈候选](docs/assets/people.png)](docs/assets/people.png) | [![第 12 轮复盘](docs/assets/review.png)](docs/assets/review.png) |

> 每一个实验的存在，都只是为了给事实一个推翻零假设的机会。
>
> *Every experiment may be said to exist only in order to give the facts a chance of disproving the null hypothesis.*
>
> ——费希尔：《实验设计》　Fisher, R. A. *The Design of Experiments.*

## 快速开始

推荐使用 Windows 10/11、64 位 Python 3.10 或 3.11。首次安装需要联网，之后可以离线使用规则模拟。

1. [下载源码 ZIP](https://github.com/Accident-Master/FisherLab/archive/refs/heads/main.zip)，解压到有写入权限的文件夹。
2. 确保终端可运行 `python --version`。双击 `Start-FisherLab.cmd`，等待依赖安装完成。浏览器会打开本机地址。
3. 点击「公交月票」，保留「透明合成基线」「离线规则」，点击「开始模拟」。在「实验复盘」中核对政策传播。
4. 保持启动窗口打开。结束时按 `Ctrl+C`。下次请使用同一浏览器和地址访问原实验。

也可在 PowerShell 中手动启动。

```powershell
git clone https://github.com/Accident-Master/FisherLab.git
cd FisherLab
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

默认监听 `127.0.0.1:8532`。如端口被占用，以终端显示的本机地址为准。GitHub Pages 仅提供公开项目介绍与预先算好的交互回放。完整实验、模型调用和数据分析在本机应用中执行。

## 可选能力

| 能力 | 使用条件 |
| --- | --- |
| 模型参与决策 | 在本机设置 DeepSeek、千问、GLM 或兼容接口。先设置预算和数据权限。在线访谈通常含反思和回答两次请求，供应商可能计费。 |
| 语义检索 | 使用 `python -m pip install -r requirements-semantic.txt`。将兼容的 BGE-small-zh-v1.5 ONNX 文件放入 `models/bge-small-zh-v1.5/`，或设置 `FISHERLAB_EMBED_MODEL_DIR`。至少需要 `model.onnx` 和 `tokenizer.json`。未配置时使用词法检索。 |
| CSS2023 | 仓库包含校准所需的分组加权比例，不含受访者记录。实录模式仅限本机，需要自行取得授权并设置 `FISHERLAB_CSS2023` 指向匹配版本的 Excel 文件。 |
| 理论干预与形式化检查 | Windows 下配置与 `formal/lean-toolchain` 一致的 Lean 及 Lake，运行 `python formal/verify_differential.py`。通过构建、公理检查与差分校验后才启用受控机制。 |
| 计量与论文 | 本机另备授权的 Stata 18 MP 及相应扩展。依模型需要使用 `reghdfe`、`csdid`、`did_imputation`、`eventstudyinteract` 等命令。Argoism 联动可通过 `FISHERLAB_ARGOISM_HOME` 指定独立安装目录。 |

## 如何解释结果

- **自然观察**以个人首次实际收到政策信息的轮次定义暴露，使用尚未获知或全程未获知的可比对照。网络位置、选择性接触与传播外溢都可能带来内生性，默认解释为模拟中的暴露相关变化。
- **随机实验**保留原始分派，按干预时点估计分派效应（ITT）。跨组传播可能产生干扰，应与实际获知分开理解。
- **事件研究**在同一表内列示事前与事后估计，图中连接相邻可估计期。缺失估计断线。事前检验不显著不能证明平行趋势。适用的置换检验设定为 500 次，自然观察中的伪队列用于诊断。

模拟结果仅用于方法研究、教学与情景探索。不能当作真实受访者证据或现实政策效果。

## 复现与开发

```powershell
.\.venv\Scripts\python.exe tools/demo.py
.\.venv\Scripts\python.exe tools/showcase.py
.\.venv\Scripts\python.exe -m pip install pytest jsonschema
.\.venv\Scripts\python.exe -m pytest -q engine/tests -rs
```

`tools/demo.py` 使用临时数据库生成演示。加上 `--write` 仅刷新 `tools/offline-sample.js`，不会覆盖官网案例。`tools/showcase.py` 离线校验公开图表，加上 `--draw` 可以重新生成图表。仅持有原实验库时才可使用 `--database` 只读核对原始回放。依赖历史人物库和私有检索语料的可选测试在资源缺失时跳过，使用 `-rs` 查看原因。

| 路径 | 内容 |
| --- | --- |
| `engine/wfl_engine` | 事件、群体网络、决策与状态演化 |
| `studio/education/fisherlab` | 调度、预算、记忆、访谈与快照 |
| `studio/lab31` | 本地服务、计量脚本与报告导出 |
| `studio/lab31/web32` | 实验应用界面 |
| `formal` · `contracts` | Lean 源码、协议及校验样例 |
| `docs` | 无需打包的项目主页 |

引擎源文件由 `studio/lab31/engine.lock.json` 校验。请保留仓库的换行规则。发布版采用独立的引擎清单，以适配可配置的本地数据路径。

### 数据与第三方组件

实验保存在 `studio/runtime/`。升级前请先停服备份该目录，避免清除浏览器的本机所有者 Cookie。请勿提交实验库、模型密钥、调查文件或个人访谈记录。使用在线模型前请核对外发权限和计费规则。

界面使用 [Lucide 图标及随附许可](studio/lab31/web32/LICENSE-lucide.txt)。本仓库不附带商业统计软件、第三方模型权重或原始调查文件。
