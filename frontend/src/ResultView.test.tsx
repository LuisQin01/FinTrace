import { it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ResultView } from "./ResultView";
it("marks remote fixture results as fictional and shows actual backend provenance", () => {
  render(
    <ResultView
      snapshotId="s"
      entities={[]}
      data={{
        mode: "fixture_model",
        dataset_kind: "fixture",
        model_execution: "remote",
        model: "provider/actual-model",
        answer: "演示回答",
        usage: { model_calls: 4, tool_calls: 2 },
      }}
    />,
  );
  expect(
    screen.getByText(/本结果使用虚构资料，不能作为真实财报结论/),
  ).toBeInTheDocument();
  expect(
    screen.getByText("真实模型＋虚构资料（fixture_model）"),
  ).toBeInTheDocument();
  expect(screen.getByText("provider/actual-model")).toBeInTheDocument();
  expect(screen.getByText("远程真实模型")).toBeInTheDocument();
  expect(screen.getByText("真实模型调用").nextElementSibling).toHaveTextContent(
    "4",
  );
});
it("does not report deterministic model steps as real model calls", () => {
  render(
    <ResultView
      snapshotId="s"
      entities={[]}
      data={{
        mode: "fixture",
        dataset_kind: "fixture",
        model_execution: "deterministic",
        model: "fixture",
        usage: { model_calls: 3, tool_calls: 2 },
      }}
    />,
  );
  expect(screen.getByText("确定性示例（fixture）")).toBeInTheDocument();
  expect(screen.getByText("真实模型调用").nextElementSibling).toHaveTextContent(
    "0",
  );
});
it("keeps the fictional warning on partial or browsed fixture data", () => {
  render(
    <ResultView
      snapshotId="s"
      entities={[]}
      datasetKind="fixture"
      data={{ assertions: [] }}
    />,
  );
  expect(
    screen.getByText(/本结果使用虚构资料，不能作为真实财报结论/),
  ).toBeInTheDocument();
  expect(screen.queryByText("真实模型调用")).not.toBeInTheDocument();
});
it("shows report period and conflicting disclosure on the selectable relation", () => {
  render(
    <ResultView
      snapshotId="s"
      entities={[]}
      data={{
        entities: [],
        assertions: [
          {
            id: "a",
            subject_id: "A",
            object_id: "B",
            predicate: "DIRECT_EQUITY",
            observed_in_report_id: "r",
            evidence_ids: ["ev"],
            conflict_group_id: "conflict",
          },
        ],
        evidence: [
          {
            id: "ev",
            report_id: "r",
            quote: "q",
            report: { id: "r", title: "测试报告", reporting_period: "2025" },
          },
        ],
        truncated: false,
      }}
    />,
  );
  expect(
    screen.getByRole("button", {
      name: /A.*直接持股.*B.*测试报告.*2025.*冲突披露/,
    }),
  ).toBeInTheDocument();
});
it("renders untrusted report text as text and refuses executable source URLs", async () => {
  const ev = {
    id: "ev",
    quote: "<img src=x onerror=alert(1)>",
    report_id: "r",
    pdf_page_index: 4,
    report: {
      id: "r",
      title: "<script>bad()</script>",
      source_url: "javascript:alert(1)",
    },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response(JSON.stringify(ev))),
  );
  const { container } = render(
    <ResultView
      snapshotId="s"
      entities={[]}
      data={{
        answer: "<svg onload=alert(1)>",
        entities: [],
        assertions: [
          {
            id: "a",
            subject_id: "A",
            object_id: "B",
            predicate: "DIRECT_EQUITY",
            evidence_ids: ["ev"],
          },
        ],
        evidence: [],
        truncated: true,
      }}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: /A.*直接持股.*B/ }));
  expect(await screen.findByText(ev.quote)).toBeInTheDocument();
  expect(container.querySelector("script,img,svg")).toBeNull();
  expect(
    screen.queryByRole("link", { name: /原始来源/ }),
  ).not.toBeInTheDocument();
  expect(screen.getByText(/结果已截断/)).toBeInTheDocument();
});

it("opens verified fixture text with its character locator, without a fake PDF or placeholder link", async () => {
  const ev = {
    id: "ev2",
    quote: "虚构乙持有虚构丙75%。",
    report_id: "r1",
    pdf_page_index: 1,
    locator: { source_format: "fixture_text", text_start: 30, text_end: 42 },
    report: {
      id: "r1",
      title: "虚构测试报告",
      source_url: "https://example.invalid/fictional-report.txt",
      text_source_available: true,
      file_available: false,
    },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response(JSON.stringify(ev))),
  );
  render(
    <ResultView
      snapshotId="fixture-2025"
      entities={[]}
      data={{
        assertions: [
          {
            id: "a2",
            subject_id: "B",
            object_id: "C",
            predicate: "DIRECT_EQUITY",
            evidence_ids: ["ev2"],
          },
        ],
        evidence: [],
      }}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: /B.*直接持股.*C/ }));
  const source = await screen.findByRole("link", {
    name: /查看完整原文并定位摘录/,
  });
  expect(source).toHaveAttribute(
    "href",
    "/api/evidence/ev2/source?snapshot_id=fixture-2025#evidence",
  );
  expect(screen.getByText(/虚构文本.*字符范围 \[30, 42\)/)).toBeInTheDocument();
  expect(screen.queryByText(/PDF 页序/)).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: /打开原始来源/ }),
  ).not.toBeInTheDocument();
});
