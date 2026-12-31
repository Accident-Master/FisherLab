[![FisherLab · 一条政策，如何穿过一座城市？](docs/assets/cover.png)](https://accident-master.github.io/FisherLab/)

<p align="center">
  <a href="https://accident-master.github.io/FisherLab/"><b>项目主页</b></a>　·　
  <a href="https://accident-master.github.io/FisherLab/#replay"><b>交互实验</b></a>　·　
  <a href="#快速开始"><b>快速开始</b></a>　·　
  <a href="https://github.com/Accident-Master/FisherLab/archive/refs/heads/main.zip"><b>下载源码</b></a>
</p>

## FisherLab 3.4

FisherLab 是一个在本机运行的计算社会科学实验室。你可以创建虚拟社区、发布政策通告，沿着逐轮收件记录观察谁先获知、谁参与讨论、谁最终采取行动。

**试一个问题**　公交月票每月 100 元，不限次数，自愿办理。如果最初只有 12 位居民收到通告，消息会在熟人之间传多远？

[回放 60 人、8 轮的实验 →](https://accident-master.github.io/FisherLab/#replay)　实验使用离线规则、透明合成人口和固定种子 42。网页只播放本仓库生成的汇总数据与虚拟节点路径，无需账号或 API Key。

![社会推演界面，展示虚拟居民的关系网络和逐轮动态](docs/assets/network.png)

*界面截图使用应用默认配置，与网页回放的首轮触达比例不同。所有人物和结果均为模拟。*

### 实验工作流

| 环节 | 可以做什么 |
| --- | --- |
| 建立社会 | 设置人口、网络、传播条件与通告轮次。选择离线规则、混合模式或全员模型决策。 |
| 观察传播 | 逐轮核对直接触达、居民转述、公开发言与定向回复。保留沉默、拒答和传播失败。 |
| 回到个人 | 在特定轮次查看居民的经历、可见收件与态度，开展快照访谈。实时访谈会记录为研究者干预。 |
| 研究复盘 | 查看逐轮变化、分组差异，导出个人时序面板。接入本机 Stata 后可进行事件研究、置换诊断与报告导出。 |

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
.\.venv\Scripts\python.exe -m pip install pytest jsonschema
.\.venv\Scripts\python.exe -m pytest -q engine/tests -rs
```

`tools/demo.py` 使用临时数据库生成演示。加上 `--write` 可刷新 `docs/sample.js`。测试会逐项比较演示数据。依赖历史人物库和私有检索语料的可选测试在资源缺失时跳过，使用 `-rs` 查看原因。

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
