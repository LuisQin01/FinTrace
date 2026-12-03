import { it, expect, vi, beforeEach } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
const snapshot = {
  id: "s1",
  snapshot_id: "s1",
  title: "审核资料",
  dataset_kind: "live",
  version: "v1",
  entity_count: 2,
  assertion_count: 1,
  report_count: 1,
};
const entity = {
  id: "e1",
  canonical_name: "甲公司",
  entity_type: "company",
  aliases: [],
};
function mockApi(kind = "live", modelConfigured = false) {
  const fetcher = vi.fn(async (url: string) => {
    const data = url.includes("/health")
      ? {
          status: "ok",
          storage_status: "ready",
          relate_version: "1.4.0",
          model_configured: modelConfigured,
        }
      : url.includes("/snapshots")
        ? { snapshots: [{ ...snapshot, dataset_kind: kind }] }
        : url.includes("/entities")
          ? { entities: [entity] }
          : {
              entities: [entity],
              assertions: [],
              evidence: [],
              truncated: false,
            };
    return new Response(JSON.stringify(data));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}
beforeEach(() => vi.unstubAllGlobals());
it("keeps deterministic demo usable without a model and disables remote mode", async () => {
  mockApi("fixture");
  render(<App />);
  expect(await screen.findByLabelText("演示方式")).toHaveValue("fixture");
  expect(
    screen.getByRole("option", { name: "真实模型＋虚构资料" }),
  ).toBeDisabled();
  expect(
    screen.getByText(/未配置模型，真实模型演示暂不可用/),
  ).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("调查问题"), "持股关系");
  expect(screen.getByRole("button", { name: "开始调查" })).toBeEnabled();
});
it("blocks remote demo if a health refresh removes model configuration", async () => {
  const fetcher = mockApi("fixture", true);
  const original = fetcher.getMockImplementation()!;
  render(<App />);
  await userEvent.selectOptions(
    await screen.findByLabelText("演示方式"),
    "fixture_model",
  );
  await userEvent.type(screen.getByLabelText("调查问题"), "持股关系");
  fetcher.mockImplementation(async (url: string) =>
    url.includes("/health")
      ? new Response(JSON.stringify({ model_configured: false }))
      : original(url),
  );
  await userEvent.click(screen.getByRole("button", { name: /刷新服务状态/ }));
  await screen.findByText(/未配置模型，真实模型演示暂不可用/);
  expect(screen.getByRole("button", { name: "开始调查" })).toBeDisabled();
  await userEvent.selectOptions(screen.getByLabelText("演示方式"), "fixture");
  expect(screen.getByRole("button", { name: "开始调查" })).toBeEnabled();
});
it("submits fixture_model only when explicitly selected and locks the mode during a run", async () => {
  const fetcher = mockApi("fixture", true);
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/api/investigations" && init?.method === "POST")
      return new Response(
        JSON.stringify({ run_id: "model-run", status: "running" }),
      );
    if (url === "/api/investigations/model-run")
      return new Promise<Response>(() => {});
    return original(url);
  });
  render(<App />);
  const mode = await screen.findByLabelText("演示方式");
  expect(mode).toHaveValue("fixture");
  await userEvent.selectOptions(mode, "fixture_model");
  expect(
    screen.getByText(/真实模型负责规划与回答措辞，资料与关系仍为虚构/),
  ).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("调查问题"), "持股关系");
  await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
  expect(mode).toBeDisabled();
  expect(screen.getByLabelText("资料集快照")).toBeDisabled();
  const call = fetcher.mock.calls.find(
    ([url]) => url === "/api/investigations",
  );
  expect(
    JSON.parse((call as unknown as [string, RequestInit])[1].body as string),
  ).toMatchObject({ mode: "fixture_model", snapshot_id: "s1" });
});
it("runs a marked fixture investigation, renders a readable path, and opens exact evidence", async () => {
  const fetcher = mockApi("fixture");
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/api/investigations" && init?.method === "POST")
      return new Response(JSON.stringify({ run_id: "r1", status: "queued" }), {
        status: 202,
      });
    if (url === "/api/investigations/r1")
      return new Response(
        JSON.stringify({
          run_id: "r1",
          status: "completed",
          revision: 2,
          events: [
            {
              tool: "query_plan",
              intent: "relation_paths",
              entities: ["甲公司", "乙公司"],
              direction: "out",
              max_depth: 2,
            },
            { tool: "find_paths", count: 1 },
          ],
          result: {
            outcome: "supported",
            answer: "虚构路径已检索",
            entities: [
              entity,
              { ...entity, id: "e2", canonical_name: "乙公司" },
            ],
            paths: [{ entity_ids: ["e1", "e2"], assertion_ids: ["a1"] }],
            assertions: [
              {
                id: "a1",
                subject_id: "e1",
                object_id: "e2",
                predicate: "DIRECT_EQUITY",
                evidence_ids: ["ev1"],
              },
            ],
            evidence: [
              {
                id: "ev1",
                report_id: "report1",
                quote: "精确测试摘录",
                pdf_page_index: 3,
                print_page_label: "二",
                report: {
                  id: "report1",
                  title: "虚构报告",
                  source_url: "https://example.com/report.pdf",
                },
              },
            ],
          },
        }),
      );
    if (url.includes("/evidence/ev1"))
      return new Response(
        JSON.stringify({
          id: "ev1",
          report_id: "report1",
          quote: "精确测试摘录",
          pdf_page_index: 3,
          print_page_label: "二",
          report: {
            id: "report1",
            title: "虚构报告",
            source_url: "https://example.com/report.pdf",
          },
        }),
      );
    return original(url);
  });
  render(<App />);
  await screen.findByText(/软件测试模式，数据为虚构/);
  await userEvent.type(
    screen.getByLabelText("调查问题"),
    "甲公司到乙公司的持股路径",
  );
  await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
  await screen.findByText("虚构路径已检索");
  await userEvent.click(
    screen.getAllByRole("button", { name: /甲公司.*直接持股.*乙公司/ })[0],
  );
  expect(await screen.findByText("精确测试摘录")).toBeInTheDocument();
  expect(screen.getByText(/PDF 页序 3/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /原始来源/ })).toHaveAttribute(
    "href",
    "https://example.com/report.pdf",
  );
  expect(screen.getByRole("button", { name: "导出 Markdown" })).toBeEnabled();
  await userEvent.click(screen.getByText(/公开工具过程/));
  const plan = screen.getByRole("region", { name: "结构化查询计划" });
  expect(plan).toHaveTextContent("甲公司 → 乙公司");
  expect(plan).toHaveTextContent("沿披露方向");
  expect(plan).toHaveTextContent("最多关系段数2");
  const call = fetcher.mock.calls.find(
    ([url]) => url === "/api/investigations",
  );
  expect(
    JSON.parse((call as unknown as [string, RequestInit])[1].body as string),
  ).toMatchObject({ mode: "fixture", snapshot_id: "s1" });
});
it("shows partial graph after technical failure without presenting a completed answer or export", async () => {
  const fetcher = mockApi("fixture");
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/api/investigations" && init?.method === "POST")
      return new Response(JSON.stringify({ run_id: "r2", status: "queued" }));
    if (url === "/api/investigations/r2")
      return new Response(
        JSON.stringify({
          run_id: "r2",
          status: "failed",
          revision: 2,
          events: [],
          result: null,
          error: {
            code: "MODEL_TIMEOUT",
            message: "模型超时",
            retryable: true,
          },
          partial_result: {
            entities: [
              entity,
              { ...entity, id: "e2", canonical_name: "乙公司" },
            ],
            assertions: [
              {
                id: "a1",
                subject_id: "e1",
                object_id: "e2",
                predicate: "DIRECT_EQUITY",
                evidence_ids: [],
              },
            ],
            evidence: [],
            paths: [{ entity_ids: ["e1", "e2"], assertion_ids: ["a1"] }],
            truncated: false,
          },
        }),
      );
    return original(url);
  });
  render(<App />);
  await screen.findByText(/软件测试模式，数据为虚构/);
  await userEvent.type(screen.getByLabelText("调查问题"), "持股路径");
  await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
  expect(
    await screen.findByText(/调查未完成，仅保留已查询到的资料/),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: /甲公司.*直接持股.*乙公司/ }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "导出 Markdown" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("找到支持证据")).not.toBeInTheDocument();
});
it("builds fixture examples from actual available entity names", async () => {
  const fetcher = mockApi("fixture");
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (url: string) =>
    url.includes("/entities")
      ? new Response(
          JSON.stringify({
            entities: [
              { ...entity, canonical_name: "虚构乙" },
              {
                ...entity,
                id: "D",
                canonical_name: "虚构星品牌",
                entity_type: "brand",
              },
            ],
          }),
        )
      : original(url),
  );
  render(<App />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: /虚构乙到虚构星品牌有哪些关系路径/,
    }),
  );
  expect(screen.getByLabelText("调查问题")).toHaveValue(
    "虚构乙到虚构星品牌有哪些关系路径？",
  );
});
it("does not replace cancelled UI with a late completed poll", async () => {
  const fetcher = mockApi("fixture");
  const original = fetcher.getMockImplementation()!;
  let resolvePoll!: (value: Response) => void;
  const pending = new Promise<Response>((resolve) => {
    resolvePoll = resolve;
  });
  fetcher.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/api/investigations" && init?.method === "POST")
      return new Response(
        JSON.stringify({ run_id: "cancel-run", status: "running" }),
      );
    if (url === "/api/investigations/cancel-run") return pending;
    if (url.endsWith("/cancel"))
      return new Response(
        JSON.stringify({
          run_id: "cancel-run",
          status: "cancelled",
          revision: 3,
          events: [],
          result: null,
        }),
      );
    return original(url);
  });
  render(<App />);
  await screen.findByText(/软件测试模式，数据为虚构/);
  await userEvent.type(screen.getByLabelText("调查问题"), "持股关系");
  await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
  await waitFor(() =>
    expect(
      fetcher.mock.calls.some(
        ([url]) => url === "/api/investigations/cancel-run",
      ),
    ).toBe(true),
  );
  await userEvent.click(screen.getByRole("button", { name: "停止" }));
  await screen.findByRole("heading", { name: "已停止" });
  await act(async () =>
    resolvePoll(
      new Response(
        JSON.stringify({
          run_id: "cancel-run",
          status: "completed",
          revision: 4,
          events: [],
          result: { answer: "晚到答案" },
        }),
      ),
    ),
  );
  expect(screen.getByRole("heading", { name: "已停止" })).toBeInTheDocument();
  expect(screen.queryByText("晚到答案")).not.toBeInTheDocument();
});
it.each(["fixture", "fixture_model"])(
  "preserves %s mode when resubmitting clarification and allows a new question",
  async (mode) => {
    const fetcher = mockApi("fixture", true);
    const original = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/investigations" && init?.method === "POST")
        return new Response(
          JSON.stringify({ run_id: "ambiguous", status: "queued" }),
        );
      if (url === "/api/investigations/ambiguous")
        return new Response(
          JSON.stringify({
            run_id: "ambiguous",
            status: "completed",
            question: "同名主体持有哪些公司？",
            revision: 2,
            events: [],
            result: {
              outcome: "needs_clarification",
              candidates: [
                {
                  name: "同名主体",
                  entities: [
                    entity,
                    { ...entity, id: "e2", canonical_name: "另一个主体" },
                  ],
                },
              ],
            },
          }),
        );
      return original(url);
    });
    render(<App />);
    await screen.findByText(/软件测试模式，数据为虚构/);
    await userEvent.type(
      screen.getByLabelText("调查问题"),
      "同名主体持有哪些公司？",
    );
    await userEvent.selectOptions(screen.getByLabelText("演示方式"), mode);
    await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
    const select = await screen.findByLabelText("确认「同名主体」对应主体");
    expect(screen.getByRole("button", { name: "开始调查" })).toBeDisabled();
    await userEvent.selectOptions(select, "e2");
    await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
    const calls = fetcher.mock.calls.filter(
      ([url]) => url === "/api/investigations",
    );
    expect(
      JSON.parse(
        (calls[1] as unknown as [string, RequestInit])[1].body as string,
      ),
    ).toMatchObject({
      mode,
      selected_entity_ids: ["e2"],
      parent_run_id: "ambiguous",
    });
    await screen.findByLabelText("确认「同名主体」对应主体");
    await userEvent.clear(screen.getByLabelText("调查问题"));
    await userEvent.type(
      screen.getByLabelText("调查问题"),
      "甲公司有哪些关系？",
    );
    expect(screen.getByRole("button", { name: "开始调查" })).toBeEnabled();
  },
);
it("shows import guidance instead of implying a live dataset when snapshots are empty", async () => {
  const fetcher = mockApi();
  const original = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (url: string) =>
    url.includes("/snapshots")
      ? new Response(JSON.stringify({ snapshots: [] }))
      : original(url),
  );
  render(<App />);
  expect(await screen.findByText("尚未导入资料集。")).toBeInTheDocument();
  expect(screen.queryByText("LIVE · 真实模型")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "开始调查" })).toBeDisabled();
});
it("disables live investigation without a model while allowing graph browsing", async () => {
  const fetcher = mockApi();
  render(<App />);
  await screen.findByText("审核资料");
  await userEvent.type(screen.getByLabelText("调查问题"), "甲公司的持股关系");
  expect(screen.getByRole("button", { name: "开始调查" })).toBeDisabled();
  expect(screen.getByText(/未配置模型/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "浏览主体关系" }));
  await waitFor(() =>
    expect(
      fetcher.mock.calls.some(
        ([url]) => url.includes("/graph?") && url.includes("snapshot_id=s1"),
      ),
    ).toBe(true),
  );
});
