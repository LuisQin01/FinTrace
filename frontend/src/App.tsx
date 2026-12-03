import { useEffect, useRef, useState } from "react";
import { ApiError, request, requestExport } from "./api";
import { isActive, mergeRun } from "./run-state";
import { ResultView } from "./ResultView";
import type { Entity, Graph, Health, Run, Snapshot } from "./types";
const statusNames: Record<string, string> = {
  queued: "等待查询",
  running: "正在调查",
  cancelling: "正在停止",
  completed: "调查完成",
  failed: "技术故障",
  cancelled: "已停止",
  interrupted: "服务重启，调查中断",
  needs_clarification: "需要确认主体",
};
const outcomeNames: Record<string, string> = {
  supported: "找到支持证据",
  insufficient_evidence: "证据不足",
  conflicting_evidence: "披露存在冲突",
  needs_clarification: "需要确认主体",
  unsupported: "超出支持范围",
};
const message = (error: unknown) =>
  error instanceof ApiError
    ? `${error.message}（${error.code}${error.retryable ? "，可重试" : ""}）`
    : error instanceof Error
      ? error.message
      : "请求失败，请检查服务连接。";
export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [snapshotId, setSnapshotId] = useState("");
  const [fixtureMode, setFixtureMode] = useState<"fixture" | "fixture_model">(
    "fixture",
  );
  const [entities, setEntities] = useState<Entity[]>([]);
  const [entityId, setEntityId] = useState("");
  const [search, setSearch] = useState("");
  const [question, setQuestion] = useState("");
  const [graph, setGraph] = useState<Graph | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [selectedIds, setSelectedIds] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [reload, setReload] = useState(0);
  const [pollRetry, setPollRetry] = useState(0);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [exporting, setExporting] = useState(false);
  const scope = useRef(0);
  const stopGuard = useRef(false);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    Promise.all([
      request<Health>("/health"),
      request<{ snapshots: Snapshot[] }>("/snapshots"),
    ])
      .then(([h, s]) => {
        if (active) {
          setHealth(h);
          setSnapshots(s.snapshots);
          setSnapshotId((current) =>
            s.snapshots.some((x) => (x.snapshot_id ?? x.id) === current)
              ? current
              : (s.snapshots[0]?.snapshot_id ?? s.snapshots[0]?.id ?? ""),
          );
        }
      })
      .catch((e) => {
        if (active) setError(message(e));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reload]);
  useEffect(() => {
    if (!snapshotId) return;
    let active = true;
    const controller = new AbortController();
    const timer = setTimeout(
      () =>
        request<{ entities: Entity[] }>(
          `/entities?snapshot_id=${encodeURIComponent(snapshotId)}&q=${encodeURIComponent(search)}`,
          { signal: controller.signal },
        )
          .then((data) => {
            if (active) {
              setEntities(data.entities);
              setEntityId((current) =>
                data.entities.some((e) => e.id === current)
                  ? current
                  : (data.entities[0]?.id ?? ""),
              );
            }
          })
          .catch((e) => {
            if (active) setError(message(e));
          }),
      search ? 250 : 0,
    );
    return () => {
      active = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [snapshotId, search]);
  useEffect(() => {
    if (!run || !isActive(run.status) || stopping) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    const id = run.run_id;
    async function poll() {
      try {
        const next = await request<Run>(
          `/investigations/${encodeURIComponent(id)}`,
          { signal: controller.signal },
        );
        if (!active || stopGuard.current) return;
        setRun((current) => mergeRun(current, next));
        setPollError("");
        if (isActive(next.status)) timer = setTimeout(poll, 800);
      } catch (e) {
        if (active && !stopGuard.current) setPollError(message(e));
      }
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [run?.run_id, run?.status, stopping, pollRetry]);
  const snapshot = snapshots.find(
    (s) => (s.snapshot_id ?? s.id) === snapshotId,
  );
  const fixture = snapshot?.dataset_kind === "fixture";
  const mode = fixture ? fixtureMode : "live";
  const busy = submitting || isActive(run?.status) || stopping;
  const candidates =
    run?.question === question.trim() ? (run?.result?.candidates ?? []) : [];
  const clarified = candidates.every((c) => selectedIds[c.name]);
  const canStart = Boolean(
    snapshot &&
    question.trim() &&
    question.trim().length <= 1000 &&
    !busy &&
    !loading &&
    (mode === "fixture" || health?.model_configured) &&
    clarified,
  );
  function clearInvestigation() {
    scope.current++;
    setRun(null);
    setGraph(null);
    setSelectedIds({});
    setError("");
    setPollError("");
  }
  function changeSnapshot(id: string) {
    if (busy || browsing) return;
    clearInvestigation();
    setSnapshotId(id);
    setFixtureMode("fixture");
    setEntities([]);
    setEntityId("");
    setSearch("");
  }
  function changeMode(next: "fixture" | "fixture_model") {
    if (
      busy ||
      browsing ||
      (next === "fixture_model" && !health?.model_configured)
    )
      return;
    clearInvestigation();
    setFixtureMode(next);
  }
  async function start() {
    if (!canStart) return;
    const token = ++scope.current;
    stopGuard.current = false;
    setSubmitting(true);
    setError("");
    setPollError("");
    setGraph(null);
    const parent = run?.run_id;
    setRun(null);
    try {
      const created = await request<{ run_id: string; status: string }>(
        "/investigations",
        {
          method: "POST",
          body: JSON.stringify({
            question: question.trim(),
            snapshot_id: snapshotId,
            mode,
            ...(Object.keys(selectedIds).length
              ? { selected_entity_ids: Object.values(selectedIds) }
              : {}),
            ...(parent ? { parent_run_id: parent } : {}),
          }),
        },
      );
      if (token === scope.current)
        setRun({
          run_id: created.run_id,
          status: created.status,
          revision: 0,
          events: [],
          result: null,
          question: question.trim(),
          snapshot_id: snapshotId,
          mode,
        });
    } catch (e) {
      if (token === scope.current) setError(message(e));
    } finally {
      if (token === scope.current) setSubmitting(false);
    }
  }
  async function stop() {
    if (!run) return;
    stopGuard.current = true;
    setStopping(true);
    setPollError("");
    try {
      const next = await request<Run>(
        `/investigations/${encodeURIComponent(run.run_id)}/cancel`,
        { method: "POST" },
      );
      setRun(next);
    } catch (e) {
      setError(`停止未确认：${message(e)}。请重试停止。`);
    } finally {
      stopGuard.current = false;
      setStopping(false);
    }
  }
  async function browse() {
    const token = ++scope.current;
    setBrowsing(true);
    setError("");
    setRun(null);
    setSelectedIds({});
    try {
      const next = await request<Graph>(
        `/graph?snapshot_id=${encodeURIComponent(snapshotId)}&entity_id=${encodeURIComponent(entityId)}`,
      );
      if (token === scope.current) setGraph(next);
    } catch (e) {
      if (token === scope.current) setError(message(e));
    } finally {
      if (token === scope.current) setBrowsing(false);
    }
  }
  async function download(format: "md" | "json") {
    if (!run) return;
    setExporting(true);
    setError("");
    try {
      const url = URL.createObjectURL(await requestExport(run.run_id, format));
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `fintrace-${run.run_id}.${format}`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(message(e));
    } finally {
      setExporting(false);
    }
  }
  const available = new Set(entities.map((e) => e.canonical_name));
  const fixtureExamples = [
    {
      names: ["虚构乙", "虚构星品牌"],
      text: "虚构乙到虚构星品牌有哪些关系路径？",
    },
    { names: ["虚构甲", "虚构星品牌"], text: "虚构甲到虚构星品牌有哪些路径？" },
    { names: ["虚构甲", "虚构同名公司"], text: "同名主体持有哪些公司？" },
    {
      names: ["虚构甲", "虚构孤立公司"],
      text: "虚构甲是否与虚构孤立公司存在关系？",
    },
  ]
    .filter((item) => item.names.every((name) => available.has(name)))
    .map((item) => item.text);
  const examples =
    fixture && fixtureExamples.length
      ? fixtureExamples
      : entities[0]
        ? [`${entities[0].canonical_name}有哪些已披露的直接持股关系？`]
        : [];
  const data = run?.result ?? run?.partial_result ?? graph;
  const queryPlan = run?.events?.find((event) => event.tool === "query_plan");
  return (
    <div className="app-shell">
      <header className="masthead">
        <a className="brand" href="/" aria-label="FinTrace 首页">
          <span className="brand-mark">
            F<span>↗</span>
          </span>
          <span>
            FinTrace<small>财报关系研究台</small>
          </span>
        </a>
        <div className="header-right">
          <span className="header-tag">
            {health?.model_configured
              ? `模型已配置 · ${health.model ?? health.provider ?? "未指定"}`
              : "LIVE 模型未就绪"}
          </span>
          <span className={`connection ${health ? "connected" : ""}`}>
            {health ? "服务已连接" : "等待连接"}
          </span>
        </div>
      </header>
      <main className="workspace">
        <div className="page-heading">
          <div>
            <p className="eyebrow">研究工作台 / INVESTIGATION</p>
            <h1>让每一段关系，都有据可查。</h1>
            <p className="subtle">
              沿财报披露追踪公司与品牌关系，回到原文核对每一个结论。
            </p>
          </div>
          <button
            className="text-button"
            onClick={() => setReload((v) => v + 1)}
            disabled={busy || loading}
          >
            刷新服务状态 ↻
          </button>
        </div>
        <section className="dataset-bar">
          <label className="snapshot-field">
            资料集快照
            <select
              value={snapshotId}
              disabled={busy || browsing}
              onChange={(e) => changeSnapshot(e.target.value)}
            >
              {!snapshots.length && (
                <option value="">
                  {loading ? "正在读取资料…" : "暂无可用快照"}
                </option>
              )}
              {snapshots.map((s) => (
                <option
                  key={s.id ?? s.snapshot_id}
                  value={s.snapshot_id ?? s.id}
                >
                  {s.title}
                </option>
              ))}
            </select>
          </label>
          <div className="dataset-stat">
            <strong>{snapshot?.entity_count ?? "—"}</strong>
            <span>主体</span>
          </div>
          <div className="dataset-stat">
            <strong>{snapshot?.assertion_count ?? "—"}</strong>
            <span>{fixture ? "测试关系" : "审核关系"}</span>
          </div>
          <div className="dataset-stat">
            <strong>{snapshot?.report_count ?? "—"}</strong>
            <span>来源报告</span>
          </div>
          <div className="dataset-version">
            <span className={`mode-badge ${fixture ? "fixture" : ""}`}>
              {!snapshot
                ? "待选择资料"
                : fixture
                  ? "FIXTURE · 虚构测试"
                  : "LIVE · 真实模型"}
            </span>
            <span className="subtle">版本 {snapshot?.version ?? "—"}</span>
          </div>
        </section>
        {fixture && (
          <div className="notice warning fixture-banner">
            <strong>软件测试模式，数据为虚构。</strong>{" "}
            {mode === "fixture_model"
              ? "真实模型负责规划与回答措辞，资料与关系仍为虚构，不能作为真实财报结论。"
              : "使用确定性模型与测试资料验证软件流程，不能作为真实财报结论。"}
          </div>
        )}
        {error && (
          <div role="alert" className="notice error">
            {error}
          </div>
        )}
        {!loading && !snapshot && !error && (
          <div className="notice">
            <strong>尚未导入资料集。</strong> 请按项目 README 使用服务端 CLI
            校验并导入资料包；导入时停止服务，完成后重启并刷新本页。
          </div>
        )}
        <div className="work-grid">
          <aside className="sidebar">
            <section className="panel question-panel">
              <div className="section-heading">
                <h2>发起调查</h2>
                <span className="step-index">01</span>
              </div>
              {fixture && (
                <label>
                  演示方式
                  <select
                    value={fixtureMode}
                    disabled={busy || browsing}
                    onChange={(e) =>
                      changeMode(e.target.value as "fixture" | "fixture_model")
                    }
                  >
                    <option value="fixture">确定性示例</option>
                    <option
                      value="fixture_model"
                      disabled={!health?.model_configured}
                    >
                      真实模型＋虚构资料
                    </option>
                  </select>
                </label>
              )}
              <label htmlFor="question">调查问题</label>
              <textarea
                id="question"
                value={question}
                maxLength={1000}
                disabled={busy}
                placeholder="例如：两家公司之间有哪些持股路径？"
                onChange={(e) => {
                  setQuestion(e.target.value);
                  setSelectedIds({});
                }}
              />
              <div className="input-caption">
                <span>支持持股、明确控制与品牌归属</span>
                <span>{question.length}/1000</span>
              </div>
              <div className="examples">
                {examples.map((example, i) => (
                  <button
                    key={example}
                    className="example"
                    disabled={busy || !snapshot}
                    onClick={() => {
                      setQuestion(example);
                      setSelectedIds({});
                    }}
                  >
                    {i === 0 && <span>试试这些问题 ↗</span>}
                    {example}
                  </button>
                ))}
              </div>
              {candidates.map((c) => (
                <label key={c.name} className="clarification">
                  确认「{c.name}」对应主体
                  <select
                    value={selectedIds[c.name] ?? ""}
                    onChange={(e) =>
                      setSelectedIds({
                        ...selectedIds,
                        [c.name]: e.target.value,
                      })
                    }
                  >
                    <option value="">请选择具体主体</option>
                    {c.entities.map((e) => (
                      <option value={e.id} key={e.id}>
                        {e.canonical_name} · {e.entity_type} · {e.id}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
              {fixture && !health?.model_configured && (
                <p className="notice warning">
                  未配置模型，真实模型演示暂不可用；仍可使用确定性示例。请在服务端配置模型后刷新状态。
                </p>
              )}
              {!fixture && !health?.model_configured && (
                <p className="notice warning">
                  未配置模型，live
                  调查暂不可用；仍可浏览资料与证据。请在服务端配置模型后刷新状态。
                </p>
              )}
              <div className="button-row">
                <button
                  className="primary"
                  disabled={!canStart}
                  onClick={start}
                >
                  {submitting ? "正在提交…" : "开始调查"}
                </button>
                <button
                  disabled={!isActive(run?.status) || stopping}
                  onClick={stop}
                >
                  {stopping ? "正在停止…" : "停止"}
                </button>
              </div>
              <p className="fineprint">
                结果限定于所选快照的报告口径；不表示关系当前仍然成立。
              </p>
            </section>
            <section className="panel browse-panel">
              <div className="section-heading">
                <h2>浏览资料图</h2>
                <span className="no-key">无需 Key</span>
              </div>
              <label htmlFor="entity-search">搜索名称或别名</label>
              <input
                id="entity-search"
                value={search}
                disabled={busy}
                placeholder="输入公司或品牌名称"
                onChange={(e) => setSearch(e.target.value)}
              />
              <select
                aria-label="浏览主体"
                value={entityId}
                disabled={busy}
                onChange={(e) => setEntityId(e.target.value)}
              >
                {!entities.length && <option value="">未找到主体</option>}
                {entities.map((e) => (
                  <option value={e.id} key={e.id}>
                    {e.canonical_name} ·{" "}
                    {e.entity_type === "brand" ? "品牌" : "公司"}
                  </option>
                ))}
              </select>
              <button
                className="full-width"
                disabled={!entityId || busy || browsing}
                onClick={browse}
              >
                {browsing ? "正在读取…" : "浏览主体关系"}
              </button>
            </section>
            <details className="panel config">
              <summary>模型与服务配置</summary>
              <dl className="metadata">
                <dt>服务商</dt>
                <dd>{health?.provider ?? "未配置"}</dd>
                <dt>模型</dt>
                <dd>{health?.model ?? "未配置"}</dd>
                <dt>Relate</dt>
                <dd>{health?.relate_version ?? "未连接"}</dd>
                <dt>存储</dt>
                <dd>{health?.storage_status ?? "未知"}</dd>
              </dl>
              <p>
                在服务端设置 LLM_PROVIDER、LLM_BASE_URL、LLM_MODEL 与
                LLM_API_KEY，然后重启服务。
              </p>
              <p>Key 仅由服务端读取。远程模型会收到问题与选中的证据摘录。</p>
            </details>
          </aside>
          <div className="results">
            <section className="results-heading">
              <div>
                <p className="eyebrow">RESEARCH RESULTS</p>
                <h2 aria-live="polite">
                  {stopping
                    ? "正在停止"
                    : run
                      ? (statusNames[run.status] ?? run.status)
                      : graph
                        ? "资料关系浏览"
                        : "等待新的调查"}
                </h2>
              </div>
              {run?.status === "completed" && (
                <div className="export-buttons">
                  <button disabled={exporting} onClick={() => download("md")}>
                    导出 Markdown
                  </button>
                  <button disabled={exporting} onClick={() => download("json")}>
                    导出 JSON
                  </button>
                </div>
              )}
            </section>
            {run?.result?.outcome && (
              <span className="outcome-badge">
                {outcomeNames[run.result.outcome] ?? run.result.outcome}
              </span>
            )}
            {pollError && (
              <div role="alert" className="notice error">
                状态读取失败：{pollError}
                <button
                  onClick={() => {
                    setPollError("");
                    setPollRetry((v) => v + 1);
                  }}
                >
                  重试读取状态
                </button>
              </div>
            )}
            {run?.error && (
              <div role="alert" className="notice error">
                {run.error.message}（{run.error.code}）
                {run.error.retryable ? " 可重新发起调查。" : ""}
              </div>
            )}
            {run?.status === "cancelled" && (
              <p className="notice">
                已停止本次调查。不会再接收晚到答案；远端请求可能仍在结束处理中。
              </p>
            )}
            {run?.status === "interrupted" && (
              <p className="notice warning">
                服务重启使本次运行中断，没有自动续跑。可点击开始调查创建新任务。
              </p>
            )}
            {busy && !data && (
              <div className="progress-box" role="status">
                <span className="spinner" />
                <div>
                  <strong>
                    {stopping ? "正在确认取消请求" : "正在检索所选资料集"}
                  </strong>
                  <p>
                    公开工具步骤将在下方更新，查询受调用次数和时间预算约束。
                  </p>
                </div>
              </div>
            )}
            {!run && !graph && !browsing && (
              <section className="empty-state">
                <div className="empty-symbol">↗</div>
                <h2>从一个问题，走到一条证据链。</h2>
                <p>
                  输入公司或品牌关系问题，或直接浏览资料图。
                  <br />
                  回答、披露路径与原文将在这里并列呈现。
                </p>
                <div className="empty-steps">
                  <span>01 确认主体</span>
                  <i>→</i>
                  <span>02 追踪关系</span>
                  <i>→</i>
                  <span>03 核对原文</span>
                </div>
              </section>
            )}
            {run?.partial_result && !run.result && (
              <p className="notice warning">
                调查未完成，仅保留已查询到的资料。以下路径与证据不代表完整调查结论，暂不可导出。
              </p>
            )}
            {data && (
              <ResultView
                data={data}
                entities={entities}
                snapshotId={snapshotId}
                datasetKind={snapshot?.dataset_kind}
              />
            )}
            {run && (
              <details className="panel process" open={isActive(run.status)}>
                <summary>
                  公开工具过程 · {run.events?.length ?? 0} 条记录
                </summary>
                {queryPlan && (
                  <section aria-label="结构化查询计划" className="query-plan">
                    <h3>结构化查询计划</h3>
                    <dl className="metadata">
                      <dt>查询类型</dt>
                      <dd>{queryPlan.intent ?? "未提供"}</dd>
                      <dt>主体</dt>
                      <dd>{queryPlan.entities?.join(" → ") || "未提供"}</dd>
                      <dt>查询方向</dt>
                      <dd>
                        {queryPlan.direction === "out"
                          ? "沿披露方向"
                          : queryPlan.direction === "in"
                            ? "逆向查找来源主体"
                            : (queryPlan.direction ?? "未提供")}
                      </dd>
                      <dt>最多关系段数</dt>
                      <dd>{queryPlan.max_depth ?? "未提供"}</dd>
                    </dl>
                  </section>
                )}
                <ol>
                  {run.events?.map((event, i) => (
                    <li key={i}>
                      <strong>{event.tool ?? "状态更新"}</strong>
                      <span>
                        {event.count != null
                          ? `返回 ${event.count} 项`
                          : (event.message ?? "")}
                      </span>
                      <small>
                        {event.time ?? ""}
                        {event.duration_ms != null
                          ? ` · ${event.duration_ms} ms`
                          : ""}
                        {event.attempt ? ` · 尝试 ${event.attempt}` : ""}
                      </small>
                    </li>
                  ))}
                </ol>
                <dl className="metadata">
                  <dt>运行 ID</dt>
                  <dd>
                    <code>{run.run_id}</code>
                  </dd>
                  <dt>耗时</dt>
                  <dd>
                    {run.result?.elapsed_ms != null
                      ? `${run.result.elapsed_ms} ms`
                      : "—"}
                  </dd>
                  <dt>模型 / 工具调用</dt>
                  <dd>
                    {run.result?.usage
                      ? `${run.result.usage.model_calls} / ${run.result.usage.tool_calls}`
                      : "—"}
                  </dd>
                  <dt>完成时间</dt>
                  <dd>{run.result?.completed_at ?? "—"}</dd>
                </dl>
              </details>
            )}
            <p className="research-note">
              研究边界 ·
              持股不自动等于控制；未找到证据不等于不存在关系。图形仅辅助阅读，原始披露与证据优先。
            </p>
          </div>
        </div>
        <footer>
          <span>FinTrace / 财报关系与证据链</span>
          <span>单快照查询 · 最多三段业务关系 · 来源可追溯</span>
        </footer>
      </main>
    </div>
  );
}
