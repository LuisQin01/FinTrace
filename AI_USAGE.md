# AI 使用说明

本项目需求由用户提供；实现过程中使用 Hermes Agent 及并行开发子代理完成代码编写、测试、公开资料候选整理和文档草拟。主会话负责集成与实际运行核验。

后续本地改进使用 Codex 及并行子代理检查和修改原文查看、持久化示例、测试与说明文档。Codex 通过 ego-browser 操作实际运行的网页，采集浏览器画面，并用 FFmpeg 剪辑、添加字幕及数据性质标注。英文解说使用 macOS 系统 Samantha 语音合成；它是解说音轨，不是被演示模型的语音输出。网页内容和模型结果不因剪辑而替换或生成。

AI 生成的关系候选不等于人工审核事实；未审核条目保持 `candidate`。虚构 fixture 仅验证软件行为；真实模型协议探针不能代替真实财报问题集评测。验收结果必须附实际日志，人工判定不由 AI 冒签。

运行时 LLM 参与问题理解与回答措辞，不能直接执行任意 Cypher、Shell、Python 或 URL 抓取。关系来自 Relate；答案引用必须属于当次检索结果。引用合法并不自动证明语义正确。

历史真实模型测试使用 SenseNova 的 `sensenova-6.8-flash-lite`。2026-12-02 与 2026-12-03 的比赛录屏使用用户授权的第三方 OpenAI 兼容服务 `https://api.laoshirenai.com/v1`，请求的模型名称为 `gpt-5.6-terra`；名称按配置和运行记录披露，不把该服务称为 OpenAI 官方接口。录屏使用 `fixture_model`：虚构资料、真实远程模型调用、真实 Relate 查询。运行配置只在服务端读取，评委使用自己的 API Key，不提供私人 `.env` 或账户访问凭证。

12月3日新版录屏对应实际运行 `a137dfad886647e39a89460b47511228`，2次模型调用、3次工具调用、10,362ms。它新增完整虚构原文、实际导出JSON和持久化重开证明的展示。持久化检查本身不调用模型，也不签署财报语义或资料权限审核。[运行证据](docs/verification/20261203/model-run.json)与[验证说明](docs/verification/20261203/verification-summary.md)随代码提供，原始视频仍仅保存在本地，尚未上传。

仓库发布由用户明确授权，包含12月3日的代码改进与脱敏验证材料。视频上传与Devpost比赛提交是独立步骤，尚未执行；代码发布不代表已经完成比赛提交。

AI-assisted development: Hermes Agent and parallel coding assistants helped implement, test, and document the initial project. Codex and parallel assistants contributed subsequent local fixes, documentation, persistence checks, browser operation and video editing. The demonstration combines actual browser capture with editorial labels, English subtitles and macOS Samantha synthetic narration; narration is not an output of the demonstrated LLM. Page content and model responses are not fabricated.

At runtime, an OpenAI-compatible LLM parses intent and composes answers from Relate evidence. Historical testing used SenseNova / `sensenova-6.8-flash-lite`; the December 2 and 3 recordings requested `gpt-5.6-terra` through a user-authorized third-party service at `https://api.laoshirenai.com/v1`. These are separate configurations and evidence records. The December 3 run is `a137dfad886647e39a89460b47511228`; its actual full-source view, JSON export and persistence evidence are shown in the updated local recording. The demonstrated data is fictional. Human data review and permissions are not signed by AI, and credentials are not included in the submission materials.
