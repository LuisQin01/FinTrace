import { useEffect, useMemo, useState } from "react";
import RelationGraph from "./RelationGraph";
import { request } from "./api";
import type { Assertion, Entity, Evidence, Graph, Result } from "./types";
const relationNames: Record<string, string> = {
  DIRECT_EQUITY: "直接持股",
  DISCLOSED_CONTROL: "披露控制",
  BRAND_OWNER: "品牌归属",
};
export function ResultView({
  data,
  entities,
  snapshotId,
  datasetKind,
}: {
  data: Result | Graph;
  entities: Entity[];
  snapshotId: string;
  datasetKind?: string;
}) {
  const [selected, setSelected] = useState("");
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const assertions = data.assertions ?? [];
  const graphEntities = useMemo(
    () => [
      ...new Map(
        [...entities, ...(data.entities ?? [])].map((e) => [e.id, e]),
      ).values(),
    ],
    [entities, data.entities],
  );
  const entityMap = new Map(graphEntities.map((e) => [e.id, e.canonical_name]));
  const name = (id: string) => entityMap.get(id) ?? id;
  const result = data as Result;
  const fixture =
    (result.dataset_kind ?? datasetKind) === "fixture" ||
    result.mode === "fixture" ||
    result.mode === "fixture_model";
  const modeNames = {
    fixture: "确定性示例",
    fixture_model: "真实模型＋虚构资料",
    live: "真实模型＋人审资料",
  };
  useEffect(() => {
    setSelected("");
    setEvidence([]);
    setError("");
  }, [data]);
  useEffect(() => {
    if (!selected) return;
    let active = true;
    const assertion = assertions.find((a) => a.id === selected);
    const ids =
      assertion?.evidence_ids ??
      result.claims
        ?.filter((c) => c.assertion_ids.includes(selected))
        .flatMap((c) => c.evidence_ids) ??
      [];
    const unique = [...new Set(ids)];
    setEvidence((data.evidence ?? []).filter((e) => unique.includes(e.id)));
    setError("");
    setLoading(true);
    Promise.all(
      unique.map((id) =>
        request<Evidence>(
          `/evidence/${encodeURIComponent(id)}?snapshot_id=${encodeURIComponent(snapshotId)}`,
        ),
      ),
    )
      .then((items) => {
        if (active) setEvidence(items);
      })
      .catch((e) => {
        if (active) setError(e.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selected, data, snapshotId]);
  const select = (id: string) => {
    setSelected(id);
  };
  const sourceFor = (a: Assertion) =>
    (data.evidence ?? []).find(
      (ev) =>
        ev.report_id === a.observed_in_report_id ||
        a.evidence_ids?.includes(ev.id),
    )?.report;
  const renderAssertion = (a: Assertion) => (
    <button
      className={`relation-row ${selected === a.id ? "selected" : ""}`}
      key={a.id}
      onClick={() => select(a.id)}
      aria-pressed={selected === a.id}
    >
      <span>{name(a.subject_id)}</span>
      <span className="relation-label">
        {relationNames[a.predicate] ?? a.predicate}
        {a.equity_pct_decimal != null ? ` · ${a.equity_pct_decimal}%` : ""} →
      </span>
      <span>{name(a.object_id)}</span>
      <span className="relation-cta">查看证据 ↗</span>
      <span className="relation-source">
        {sourceFor(a)?.title ?? a.observed_in_report_id ?? "来源详见证据"} ·{" "}
        {sourceFor(a)?.reporting_period ?? "报告期未提供"}
        {a.conflict_group_id ? " · 冲突披露" : ""}
      </span>
    </button>
  );
  const safeUrl = (url?: string) => {
    if (!url || !/^https?:\/\//i.test(url)) return undefined;
    try {
      const host = new URL(url).hostname;
      return host === "invalid" || host.endsWith(".invalid") ? undefined : url;
    } catch {
      return undefined;
    }
  };
  return (
    <>
      {fixture && (
        <p className="notice warning">
          本结果使用虚构资料，不能作为真实财报结论。
        </p>
      )}
      {(result.mode || result.model || result.usage) && (
        <section className="panel" aria-label="结果运行信息">
          <dl className="metadata">
            <dt>调查方式</dt>
            <dd>
              {result.mode
                ? `${modeNames[result.mode]}（${result.mode}）`
                : "未提供"}
            </dd>
            <dt>模型</dt>
            <dd>{result.model ?? "未提供"}</dd>
            <dt>模型执行</dt>
            <dd>
              {result.model_execution === "remote"
                ? "远程真实模型"
                : result.model_execution === "deterministic"
                  ? "确定性示例"
                  : "未提供"}
            </dd>
            <dt>真实模型调用</dt>
            <dd>
              {result.model_execution === "remote"
                ? (result.usage?.model_calls ?? "—")
                : result.mode === "fixture" ||
                    result.model_execution === "deterministic"
                  ? 0
                  : "—"}
            </dd>
            <dt>工具调用</dt>
            <dd>{result.usage?.tool_calls ?? "—"}</dd>
          </dl>
        </section>
      )}
      {result.answer && (
        <section className="answer-card">
          <div className="eyebrow">调查回答</div>
          <p className="answer">{result.answer}</p>
          {result.claims?.map((claim, i) => (
            <div className="claim" key={i}>
              <p>{claim.text}</p>
              {claim.assertion_ids.map((id) => (
                <button
                  className="citation"
                  onClick={() => select(id)}
                  key={id}
                >
                  断言 {id}
                </button>
              ))}
            </div>
          ))}
        </section>
      )}
      {(result.gaps?.length ?? 0) > 0 && (
        <div className="notice warning">
          <strong>证据缺口</strong>
          <ul>
            {result.gaps?.map((gap, i) => (
              <li key={i}>{gap}</li>
            ))}
          </ul>
        </div>
      )}
      {result.warnings?.map((warning, i) => (
        <p className="notice warning" key={i}>
          {warning}
        </p>
      ))}
      {data.truncated && (
        <p role="status" className="notice warning">
          结果已截断：当前仅返回 {assertions.length} 条关系，不能视为全部关系。
        </p>
      )}
      <section className="panel paths">
        <div className="section-heading">
          <h2>关系路径</h2>
          <span className="subtle">{assertions.length} 条披露关系</span>
        </div>
        <p className="subtle">
          按原始披露方向展示 · 最多三段 · 点击一段查看对应原文
        </p>
        {assertions.length > 0 && (
          <RelationGraph
            entities={graphEntities}
            assertions={assertions}
            selected={selected}
            onSelect={select}
          />
        )}
        {result.paths?.map((path, i) => (
          <div className="text-path" key={i}>
            <span className="eyebrow">路径 {i + 1}</span>
            <p>{path.entity_ids.map(name).join(" → ")}</p>
            {path.assertion_ids.map((id) => {
              const a = assertions.find((x) => x.id === id);
              return a ? (
                renderAssertion(a)
              ) : (
                <button key={id} onClick={() => select(id)}>
                  查看断言 {id}
                </button>
              );
            })}
          </div>
        ))}
        {!result.paths?.length && assertions.map(renderAssertion)}
        {!assertions.length && (
          <div className="empty compact">
            当前返回内容未包含可展示的关系。未找到支持路径不代表双方没有关系。
          </div>
        )}
      </section>
      <section className="panel evidence-panel" aria-label="证据详情">
        <div className="section-heading">
          <h2>原文与来源</h2>
          <span className="subtle">逐条核查</span>
        </div>
        {!selected && (
          <div className="empty compact">
            选择一段关系，查看精确摘录、报告口径与页码。
          </div>
        )}
        {selected && (
          <p className="selected-label">
            已选择断言 <code>{selected}</code>
          </p>
        )}
        {assertions.find((a) => a.id === selected)?.qualifier_text && (
          <p className="notice">
            限定条件：
            {assertions.find((a) => a.id === selected)?.qualifier_text}
          </p>
        )}
        {loading && <p role="status">正在读取证据…</p>}
        {error && (
          <p role="alert" className="notice error">
            {error}
          </p>
        )}
        {selected && !loading && !evidence.length && (
          <p>该断言未返回证据详情，请检查后端引用完整性。</p>
        )}
        {evidence.map((ev) => (
          <article className="evidence-card" key={ev.id}>
            <div className="evidence-id">{ev.id}</div>
            <blockquote>{ev.quote}</blockquote>
            <h3>{ev.report?.title ?? ev.report_id}</h3>
            <p className="page-label">
              {ev.locator?.source_format === "fixture_text" ? (
                <>
                  虚构文本 · 字符范围 [{ev.locator.text_start},{" "}
                  {ev.locator.text_end})（从 0 开始）
                </>
              ) : (
                <>
                  PDF 页序 {ev.pdf_page_index ?? "未提供"}（从 1 开始） ·
                  印刷页码 {ev.print_page_label ?? "未提供"}
                </>
              )}
            </p>
            <dl className="metadata">
              <dt>发布者</dt>
              <dd>{ev.report?.publisher ?? "未提供"}</dd>
              <dt>报告期</dt>
              <dd>{ev.report?.reporting_period ?? "未提供"}</dd>
              <dt>取得日期</dt>
              <dd>{ev.report?.retrieved_at ?? "未提供"}</dd>
              <dt>原文匹配</dt>
              <dd>{ev.quote_match_status ?? "未提供"}</dd>
            </dl>
            {safeUrl(ev.report?.source_url ?? ev.source_url) && (
              <a
                href={safeUrl(ev.report?.source_url ?? ev.source_url)}
                target="_blank"
                rel="noopener noreferrer"
              >
                打开原始来源 ↗
              </a>
            )}
            {ev.report?.text_source_available && (
              <a
                className="local-file"
                href={`/api/evidence/${encodeURIComponent(ev.id)}/source?snapshot_id=${encodeURIComponent(snapshotId)}#evidence`}
                target="_blank"
                rel="noopener noreferrer"
              >
                查看完整原文并定位摘录 ↗
              </a>
            )}
            {!ev.report?.file_available &&
              !ev.report?.text_source_available && (
                <p className="subtle">
                  本页暂无可用的本地原文入口，请核对来源及分发权限。
                </p>
              )}
            {ev.report?.file_available && (
              <a
                className="local-file"
                href={`/api/reports/${encodeURIComponent(ev.report_id)}/file?snapshot_id=${encodeURIComponent(snapshotId)}#page=${ev.pdf_page_index ?? 1}`}
                target="_blank"
                rel="noopener noreferrer"
              >
                打开本地 PDF ↗
              </a>
            )}
            <details>
              <summary>来源校验与授权信息</summary>
              <p>
                SHA-256：<code>{ev.report?.sha256 ?? "未提供"}</code>
              </p>
              <p>
                {ev.report?.source_rights_note ??
                  "未提供分发说明，请核对原始来源。"}
              </p>
              <p>原文匹配只说明摘录可定位，关系语义仍以审核记录为准。</p>
            </details>
          </article>
        ))}
      </section>
    </>
  );
}
