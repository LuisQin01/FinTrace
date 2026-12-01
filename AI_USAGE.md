# AI 使用说明

本项目需求由用户提供；实现过程中使用 Hermes Agent 及并行开发子代理完成代码编写、测试、公开资料候选整理和文档草拟。主会话负责集成与实际运行核验。

AI 生成的关系候选不等于人工审核事实；未审核条目保持 `candidate`。虚构 fixture 仅验证软件行为；真实模型协议探针不能代替真实财报问题集评测。验收结果必须附实际日志，人工判定不由 AI 冒签。

运行时 LLM 参与问题理解与回答措辞，不能直接执行任意 Cypher、Shell、Python 或 URL 抓取。关系来自 Relate；答案引用必须属于当次检索结果。引用合法并不自动证明语义正确。

仓库发布由用户明确授权；发布代码不等于完成 Devpost 比赛提交。

AI-assisted development: Hermes Agent and parallel coding assistants helped implement, test, and document this project. At runtime, an OpenAI-compatible LLM parses intent and composes answers from retrieved evidence. The exercised provider/model is SenseNova / sensenova-6.8-flash-lite. Human data review and permissions are not signed by AI.
