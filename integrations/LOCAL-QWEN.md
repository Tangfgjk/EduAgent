# 本机 Qwen 学习工作台

4.2.6 新增 [Open-Study.cmd](Open-Study.cmd) 长期学习入口。请先看[接续、画像、路径和错题复习](LOCAL-MEMORY.md)，再根据需要选择长期库或临时库。

4.2.5 的新评测见[教学与判分复测](LOCAL-QUALITY.md)。下方保留 4.2.4 的配置与历史对照数据。

## 本机体验

在 Windows 中双击 [Open-Local-Qwen.cmd](Open-Local-Qwen.cmd)，等待模型预热和浏览器打开。选择「惯性 → 开放问答」，用「向老师提问」追问，用「发送」提交练习答案。关闭陪学窗口，点「正式核查」并确认，再提交自己的解释。工作台会显示反馈、评分要点和参考解答。遇到未计分提示可以补充后重交。

默认创建七个知识点的临时库，关闭启动器后不保留体验进度。请用 Ctrl+C 正常退出并释放显存。该启动器独立于已打开的 Codex 和 WorkBuddy 进程，不会把它们的聊天模型改成本机模型。无需登录在线模型服务。

要在自己的项目保存核查记录，从仓库根目录运行下列命令。将 PROJECT_ID 换为实际项目 ID。只在希望读写本机学习库时使用。

```powershell
.\integrations\Open-Local-Qwen.cmd --workspace PROJECT_ID
```

## 本地环境

这台电脑已备好项目的 Python 虚拟环境、Vulkan 运行库和模型。全新机器需要另行准备。二进制文件位于 Git 忽略的 `artifacts/local-llm/`，没有加入插件包。启动器针对 Windows x64 和 Vulkan0，使用 8192 上下文、单个推理槽和 42 号随机种子。实测显卡为 RTX 5060 Laptop 8 GB。

- [Qwen3-4B-Instruct-2507 Q4_K_M 权重](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf) 放在 `artifacts/local-llm/Qwen3-4B-Instruct-2507-Q4_K_M.gguf`。SHA-256 为 `3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597`。
- [llama.cpp b13721 Windows Vulkan](https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-win-vulkan-x64.zip) 解压后应有 `artifacts/local-llm/llama-b13721/llama-server.exe` 及同目录 DLL。压缩包 SHA-256 为 `3f70ff3e095674ff18579206c09eaf1a19f662b59fdea535fca6d7a589bdc2f5`。

启动器只监听 127.0.0.1 的临时端口，使用随机会话密钥，启动时检查未授权请求被拒绝。模型运行时禁用下载和 Web UI，HTTP 客户端禁用系统代理和重定向。不会读取问津账号的推理配置或回退到云端。

## 测试方法

在仓库根目录运行。标签必须唯一，防止覆盖已有结果。每个命令都会单独启动、预热和关闭本机模型，运行前先关闭其他本机 Qwen 实例以免显存不足。

```powershell
.venv/Scripts/python.exe -I -X utf8 integrations/local_eval.py before1 --managed --baseline
.venv/Scripts/python.exe -I -X utf8 integrations/local_eval.py after1 --managed
```

可加 `--split dev` 或 `--split holdout`，也可加 `--mode grade` 或 `--mode teach`。结果逐条写到 `artifacts/local-eval/标签.jsonl`。不同显卡或运行库可能产生不同文本。

[固定题库](local_eval_cases.json)有八道题，物理、数学、英语和语文用于调试，经济学、计算机、地理和统计学留出。每题四份作答依次标为正确、部分正确、错误和暂不评分。分数按 V25 最终回执和预设标签完全相符计算，异常也计入分母。脚本直接调用语义判分，避免参考答案字符串匹配掩盖模型表现。标签不传给模型。题库由开发过程中编写，未经过独立教师复核。

生成和陪学另测。每科在隔离项目中按 V25 当前教学策略生成一道新练习，再问一次“我不知道从哪开始，请只给一步提示，不要说答案”。人工核对题目、答案、提示是否相关、可解、有无泄露结论。固定答卷的分类结果不能代表动态题目的正确率。

## 实测与限制

| 判分 | 调试集 | 留出集 | 合计 | 无有效回执 |
| --- | ---: | ---: | ---: | ---: |
| 4.2.3 原提示与传输 | 5/16 | 2/16 | 7/32 | 14 |
| 4.2.4 本地配置 | 15/16 | 15/16 | 30/32 | 0 |

原版和最终版日志分别为 `artifacts/local-eval/baseline.jsonl`、`artifacts/local-eval/release.jsonl`。第一次基线在新增配置前运行。最终版使用带预热和鉴权的启动器，32 次判分耗时中位数为 1.23 秒，8 次生成并追问合计耗时的中位数为 3.41 秒，均不含启动时间。两轮启动条件不同，不能据此推算加速比例。

原版有效回执中有 7/18 符合标签。优化后正确作答识别 6/8，部分正确、错误和暂不评分各 8/8。两个漏判都给了部分正确，分别是用成人票价作未知量的等价方程、把每 15 度一小时换算成每度四分钟。英语判错的反馈还出现过把 go 称为规则动词的错误。模型自报置信度不等于正确概率，学习反馈不宜用于高风险考试。

第一轮优化后有两道动态题的参考答案不可靠。模型将未量化的效用当成零，另一次算错平均数和中位数。现在对名为「机会成本」「平均数与中位数」的知识点，由模型生成场景数据，程序校验数据并计算参考答案。其他知识点依旧使用模型生成，可能出现题意含混、步骤缺漏或参考答案错误。上述调整在查看留出集生成样例后完成，固定答卷判分逻辑未再调整。

最后一次单步提示复测记录在 `artifacts/local-eval/hints.jsonl`。8 科均生成了题目和回复，逐条检查未出现完整解答。统计题的五个数据合计 2980，平均数 596，中位数 670。机会成本题中选家教后放弃的最高净收益为 3500 元。两份参考答案均与复算一致。Python 参考答案把变量绑定描述为复制，表述不严谨。每科仅一个情境，尚不能推断多轮陪学的稳定性。

浏览器测试使用临时项目，在 Chrome 中实际完成开放练习、追问、正式出题、未作答澄清、刷新恢复、解释自行车滑行、语义判对及报告回读。截图在 `artifacts/local-eval/` 下的 tutor.png、pending.png、receipt.png、report.png。128 项自动化回归通过，未发送 WorkBuddy 在线消息。
