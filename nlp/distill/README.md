# PlateWise 餐食问答蒸馏

这条流程覆盖当前单餐的报告解释和对上一条建议的追问。FastAPI 保留既有餐食计算和资料更新逻辑。符合范围的只读问答由 LangChain 调用本地模型，LangGraph 检查数量、单位和引用。输出格式或证据校验失败时重试一次，模型不可用或校验仍失败时返回原有回答。校验能发现未记录的数量和引用 ID，完整语义和餐食范围还需要按测试题逐条评分。

## 数据与对照组

- [candidates.jsonl](data/candidates.jsonl) 是 108 条虚构餐食候选题，按餐食分成 96 条训练题和 12 条验证题，教师答案待生成和审核。
- [heldout.jsonl](data/heldout.jsonl) 冻结了 20 条测试题、上一条建议、餐食事实、指南片段和评分要点。测试数据与训练和验证的餐食分组互斥。
- 模板组走原有 `/chat-turn`。基础学生与 LoRA 学生使用相同快照、提示、长度上限和贪心解码。比较后两个组可以观察 LoRA 的作用。

## 安装和运行模板基线

从仓库根目录执行。训练机器先按 PyTorch 官方说明安装适合 GPU 驱动的 PyTorch，或者为 CPU 检查安装 CPU 版本。模板基线和 FastAPI 运行只需第一份依赖。

```bash
python -m pip install -r nlp/requirements.txt
cd nlp
mkdir -p /tmp/platewise
python -m distill.eval --cases distill/data/heldout.jsonl \
  --systems template --output /tmp/platewise/template.jsonl
```

## 生成并核验教师答案

给 `PLATEWISE_TEACHER_API_KEY` 注入百炼凭据。命令默认使用百炼的 OpenAI 兼容地址。手边已有本地教师服务时，可以用 `--base-url` 指向该服务并传入服务所要求的认证配置。请记录实际教师版本。若生成中断，使用相同参数加 `--resume` 继续。

```bash
python -m distill.teacher --cases distill/data/candidates.jsonl \
  --model qwen-plus --output /tmp/platewise/teacher.jsonl
```

复制到 `/tmp/platewise/reviewed.jsonl`，逐条核对回答的指代、数字、单位、范围、引用和信息不足时的澄清。修改有问题的 `answer` 或移除该行。核验通过后才设置 `reviewed: true`，保留原始 `teacher_raw`。预期训练和验证各保留至少一组餐食。训练只读取审核后的文件。

## 训练、重载与评测

在国内可从 ModelScope 下载 `Qwen/Qwen2.5-0.5B-Instruct` 的固定版本到本地目录。建议先用这个型号测试成本和效果，再考虑 1.5B。以下命令从 `nlp/` 运行，将 `BASE_MODEL_DIR` 设为下载好的快照路径，并记录其发布版本。正式训练在 GPU 上跑。CPU 冒烟可加 `--cpu --max-steps 2 --gradient-accumulation 1` 并用少量已核验样本。

```bash
python -m pip install -r distill/requirements.txt
: "${BASE_MODEL_DIR:?Set the path to the pinned model snapshot}"
python -m distill.train --model "$BASE_MODEL_DIR" \
  --data /tmp/platewise/reviewed.jsonl --output /tmp/platewise/lora
python -m distill.eval --cases distill/data/heldout.jsonl \
  --systems template base lora --model "$BASE_MODEL_DIR" \
  --adapter /tmp/platewise/lora/adapter --training-data /tmp/platewise/reviewed.jsonl \
  --output /tmp/platewise/ablation.jsonl --blind /tmp/platewise/blind.jsonl
```

训练设置是 LoRA rank 8、alpha 16、dropout 0.05、学习率 1e-4、两轮、最大长度 1024、梯度累积 8、种子 42。SFT 只对助手答案计算损失。GPU 支持 BF16 时优先使用它，按验证集 loss 保存最佳适配器。运行配置、数据哈希和验证指标可在 `lora/run.json` 复查。

评审者只需看 `blind.jsonl`，给每个 `blind_id` 填三个布尔值 `coverage`、`numbers_units_scope` 和 `grounded`，保存成独立 JSONL。然后运行

```bash
python -m distill.eval --output /tmp/platewise/ablation.jsonl \
  --scores /tmp/platewise/scores.jsonl
```

第一版固定测试集允许发现回归和具体改善。汇报每个维度的通过数与总题数。逐题文件里的延迟是本次进程的墙钟耗时，启动和模型安装另行计量。采用同一份测试集比较量化前后的质量。

## 本地 CPU 或 GPU 服务

从 `nlp/` 合并适配器和基座。

```bash
python -m distill.export --model "$BASE_MODEL_DIR" \
  --adapter /tmp/platewise/lora/adapter --output /tmp/platewise/merged
```

CPU 部署可以用 llama.cpp 转换和量化，再开一个仅监听回环地址的服务。以下命令假定已安装 llama.cpp 的工具，并按它的说明安装转换脚本依赖。小模型适合先尝试 Q4_K_M，实际质量和速度以部署机器测量为准。

```bash
python /path/to/llama.cpp/convert_hf_to_gguf.py /tmp/platewise/merged \
  --outfile /tmp/platewise/chat-f16.gguf --outtype f16
llama-quantize /tmp/platewise/chat-f16.gguf /tmp/platewise/chat-q4.gguf Q4_K_M
llama-server --model /tmp/platewise/chat-q4.gguf --alias platewise-chat \
  --host 127.0.0.1 --port 8080 --ctx-size 4096
```

在 CUDA 版 llama.cpp 上可将同一 GGUF 的模型层卸载到显卡。云 GPU 如果要直接运行合并后的 Hugging Face 权重，也可以用 `vllm serve /tmp/platewise/merged --served-model-name platewise-chat --host 127.0.0.1 --port 8080 --max-model-len 4096`。下面从 `nlp/` 启动 FastAPI 并在网页上发起餐食问答。

```bash
export PLATEWISE_CHAT_MODEL=platewise-chat
export PLATEWISE_CHAT_BASE_URL=http://127.0.0.1:8080/v1
python -m uvicorn nlp_api:app --host 127.0.0.1 --port 9000
```

如果自建推理服务启用了鉴权，通过 `PLATEWISE_CHAT_API_KEY` 注入服务密钥。未配置 `PLATEWISE_CHAT_MODEL` 时使用原有回答。启用模型后，`/chat-turn` 的 `chatbot` 字段会返回 `status`、`attempts`、`source_ids` 和 `fallback_reason`。正式部署前可在当前环境运行 `python -m unittest -v test_chatbot_agent` 验证路由和回退。

本地或自建 GPU 服务的问答不产生模型供应商按 token 计费，按需支付本机电费或服务器费用。教师生成可能产生一次性 API 费用。原有图像分析仍使用项目的 Gemini 配置。

[Qwen2.5-0.5B-Instruct](https://modelscope.cn/models/Qwen/Qwen2.5-0.5B-Instruct) · [llama.cpp](https://github.com/ggml-org/llama.cpp) · [PyTorch](https://pytorch.org/get-started/locally/)
