# FinTrace 前端

React + TypeScript + Vite 中文研究工作台，Cytoscape.js 按需加载展示有向断言。所有业务结果均来自后端 `/api`，前端没有预置结果或 Key 存储。

## 本地运行

建议 Node.js 24 LTS（开发验证环境为 Node 24.21.0）。在本目录执行：

```sh
npm ci
npm run dev
```

Vite 默认地址为 `http://127.0.0.1:5173`，将 `/api` 代理到 `http://127.0.0.1:8000`。后端按仓库 README 启动；未启动时页面明确显示请求失败。

```sh
npm test
npm run build
```

生产输出位于 `dist/`，由 Python 服务提供同源页面与 `/api`。生产不需要 Vite 服务。

## 已实现

- 快照选择、数据范围与版本、fixture/live 标记、模型配置状态。
- 基于实际实体的示例、自然语言输入、主体搜索、歧义选择及关联新调查。
- 800ms 短轮询、停止、revision/运行 ID/生命周期检查、错误后手动恢复轮询。
- 答案、缺口、冲突与截断提示；有向图与始终可用的文字路径；点击断言定位原文。
- 原始来源链接、PDF 物理页序（从 1 开始）、印刷页码、报告期、来源校验与授权信息。
- 无 Key 图浏览；live 缺配置时禁用提交；fixture 显著标注虚构软件测试。
- `partial_result` 保留失败或取消前已查询资料，明确未完成，不开放导出。
- 从后端下载 Markdown/JSON，不在前端重新编造导出内容。
- 公开工具事件与耗时、调用统计；不展示模型隐藏思维链。
- 响应式布局、键盘可操作文字路径、安全文本输出及 HTTP(S) 来源白名单。

## 接口细节

模式由选中快照的 `dataset_kind` 决定；禁止模式与资料混用。`GET /api/graph` 供无 Key 浏览。结果支持 `entities/assertions/evidence`，证据详情读取 `GET /api/evidence/{id}?snapshot_id=...`。证据内的 `report.file_available=true` 时才显示本地 PDF 入口；当前接口若不提供该可选字段，仍提供原始来源入口和说明。

取消请求确认前显示「正在停止」，并暂停轮询、丢弃已在途响应；取消失败明确提示未确认，并恢复状态读取。confirmed cancelled/failed/completed/interrupted 终态不能被晚到轮询改写。

测试中的接口响应是明确的模拟数据，用来验证前端行为；Cytoscape 方向测试使用真实库的 headless 模式。它们不代表真实 Relate/模型端到端验收。浏览器已检查 390px 与 1440px 下的页面布局，完整后端流程需在服务运行后继续验证。
