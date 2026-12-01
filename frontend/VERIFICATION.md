# 前端早期验证记录（历史）

本文保留开发初期的14项测试与当时服务未启动的观察，不代表当前版本状态。当前公开版本验证见 [发布说明](../docs/publication.md)。

## 实际执行

- Node.js `v24.21.0` / npm `11.19.0`。
- `npm install` 完成，提交范围保留 `package-lock.json`。
- 初次安装发现 Vitest 3 的传递依赖告警，已升级 Vitest 至 5.1.2；最终 `npm audit` 输出 `found 0 vulnerabilities`。
- `npm test`：6 个测试文件、14 项测试全部通过。
- `npm run build`：`tsc -b` 通过，Vite 6.4.6 构建 36 个模块成功。产物在 `dist/`，Cytoscape 单独按需加载。
- Ego Browser 实际打开 Vite 页面；390px 宽度时 `innerWidth=390`、`scrollWidth=390`，1440px 时两者均为 1440。截图检查未发现文字遮挡或明显横向溢出。

## 测试覆盖

1. HTTP 结构化错误保留 code、message、retryable、status。
2. 服务端导出内容原样下载，未完成调查的 409 错误可读。
3. cancelled 终态拒绝晚到 completed。
4. 旧 revision 与不同 run_id 的响应被丢弃。
5. 无 Key 禁用 live 提交，允许调用图浏览 API。
6. fixture 明确标注、提交正确模式、轮询完成结果、文字路径点击读取精确证据。
7. failed + partial_result 保留路径并标记未完成，不提供导出。
8. fixture 示例只使用后端返回的实际实体。
9. 真实挂起 Promise 模拟在途轮询，取消后晚到结果不覆盖 UI。
10. 消歧提交 selected_entity_ids 与 parent_run_id；改问新问题不受旧候选阻塞。
11. 空快照显示导入指引，不误标已选 live 数据。
12. Cytoscape headless 实际验证有向边与平行断言标识。
13. 模型/报告 HTML 作为文本渲染，拒绝 javascript: 来源，显示截断状态。
14. 可选择关系显示报告期与冲突披露标记。

采用测试先失败、再实现通过的迭代；安全文本测试和取消组件测试也用于补充已实现行为的回归覆盖。HTTP 组件测试使用明确模拟响应，不冒充后端运行证据。

## 未完成的集成验收

检查时 `curl http://127.0.0.1:8000/api/health` 返回连接失败；浏览器显示真实代理错误，未注入模拟后端。因而未宣称真实服务、Relate、模型端到端通过。待主会话启动后端后验证 fixture 调查、图画布点击、真实证据与下载，再另行进行 live 模型验收。

本地 PDF 入口要求证据嵌套 report 返回可选 `file_available=true`；否则显示原始 source_url 及没有本地 PDF 入口的说明。原始来源 URL 保留原值，仅允许 HTTP(S) 链接。
