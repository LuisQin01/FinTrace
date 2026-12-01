# Fictional evaluation questions

The public repository includes two fictional question sets:

- `fixture-questions.jsonl`: deterministic fixture cases for supported paths, conflicting evidence, ambiguous entities, missing evidence, and unsupported questions.
- `model-fixture-20.jsonl`: fictional questions for a separately configured real-model run. The question set is not a report of successful execution or human-scored accuracy.

Evaluation questions are separate from product retrieval data. `human_judgment` must remain empty until an actual reviewer evaluates the result. Checking an outcome or citation ID does not establish semantic correctness.

Stop any server using the selected runtime before using the evaluation CLI against it. Use a new output path for every run; existing outputs are not overwritten. Run `uv run fintrace evaluate --help` for options.

真实财报候选问题集仅保留在本地，未包含在公开仓库中，也未作为真实业务验收金标准。历史模型运行记录和个人审核记录不随本次发布提供。虚构资料的软件测试与真实财报准确率分别判断。
