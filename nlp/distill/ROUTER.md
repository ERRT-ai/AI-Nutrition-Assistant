# PlateWise 意图路由 LoRA-SFT

第一轮训练从口语请求提取意图和执行参数。这里的评测返回结构化计划，查询、汇总和写入由现有业务流程执行。离线预测暂未连到聊天接口或数据库。

| 意图 | 参数 |
| --- | --- |
| `record_query` | 今天、昨天、最近 N 天或当前餐，热量、糖和钠可多选 |
| `record_explain` | 相同的时间和指标参数，交给独立的解释流程 |
| `meal_edit` | 当前餐食材，实吃克数或相对原份量的比例 |
| `profile_update` | 新增过敏项或更新饮食目标 |
| `other` | 交还现有聊天流程 |

`status` 是 `ready`、`clarify` 或 `other`。例如「那昨天呢？」可继承上一轮指标。缺少对象、时间、指标或份量时，计划列出需要补充的字段。「米饭吃了一半，告诉我更新后的热量」按修改、查询的顺序输出两个步骤。最近 N 天由业务代码按用户时区解析为日期，响应展示实际记录覆盖范围。

## 数据与评测

[router_train.jsonl](data/router_train.jsonl) 是 76 个训练样本和 16 个验证样本。[router_heldout.jsonl](data/router_heldout.jsonl) 是 30 个留出用例。问题和参考标签均为本次设计的合成用例。训练与验证、测试按变体组分开，测试集只用于最终对照。参考标签经过模式和上下文检查，可逐条查看。训练初始版本使用这些编写好的结构化目标做 LoRA-SFT。

评测记录格式有效率、意图顺序全对、所有参数全对、完整计划全对，以及无需写入的请求中拟发起写入的次数。评分把同一过敏原的已知别名归一，例如「花生」和 `peanut`。规则组使用现有意图与修改检测器，见 `distill/router_eval.py` 的映射。旧规则没有日期范围和多指标查询路由，规则分数反映它在这组新任务上的覆盖。基础模型和 LoRA 模型使用相同提示、测试输入和贪心解码。

从 `nlp/` 开始。已安装项目运行依赖时可以直接跑规则组。

```bash
mkdir -p /tmp/platewise-router
python -m distill.router_eval --cases distill/data/router_heldout.jsonl \
  --systems rules --output /tmp/platewise-router/rules.jsonl
```

正式训练使用固定版本的 `Qwen/Qwen2.5-0.5B-Instruct` 快照。下载后把 `BASE_MODEL_DIR` 设为快照目录。按训练机器驱动安装 PyTorch，再安装 `distill/requirements.txt`。CPU 冒烟可加 `--cpu --max-steps 8 --gradient-accumulation 1 --max-length 1536`。

```bash
python -m distill.train --task router --data distill/data/router_train.jsonl \
  --model "$BASE_MODEL_DIR" --output /tmp/platewise-router/train
python -m distill.router_eval --cases distill/data/router_heldout.jsonl \
  --systems rules base lora --model "$BASE_MODEL_DIR" \
  --adapter /tmp/platewise-router/train/adapter \
  --training-data distill/data/router_train.jsonl \
  --output /tmp/platewise-router/comparison.jsonl
```

训练后保留适配器、`run.json` 和对照输出。若后续接入业务执行，先对写入参数做确定性校验，再测真实查询覆盖、重复提交和误触发写入。部署格式可沿用[问答部署说明](README.md)中的基座合并和 GGUF 转换步骤。路由适配器使用 `intent_router.py` 定义的提示和输出协议。
