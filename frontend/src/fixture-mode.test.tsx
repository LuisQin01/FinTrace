import { it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";

beforeEach(() => vi.unstubAllGlobals());
function setup() {
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown;
    if (url.endsWith("/health")) data = { model_configured: true };
    else if (url.endsWith("/snapshots"))
      data = {
        snapshots: [
          {
            id: "fixture",
            snapshot_id: "fixture",
            title: "虚构快照",
            dataset_kind: "fixture",
          },
          {
            id: "reviewed",
            snapshot_id: "reviewed",
            title: "人审快照",
            dataset_kind: "live",
          },
        ],
      };
    else if (url.includes("/entities"))
      data = {
        entities: [
          { id: "e", canonical_name: "同名主体", entity_type: "company" },
        ],
      };
    else if (url === "/api/investigations" && init?.method === "POST")
      data = { run_id: "r", status: "queued" };
    else if (url === "/api/investigations/r")
      data = {
        run_id: "r",
        question: "同名主体持股",
        mode: "fixture_model",
        status: "completed",
        revision: 1,
        events: [],
        result: {
          answer: "旧答案",
          outcome: "needs_clarification",
          candidates: [
            {
              name: "同名主体",
              entities: [
                { id: "e", canonical_name: "同名主体", entity_type: "company" },
              ],
            },
          ],
        },
      };
    else
      data = { entities: [], assertions: [], evidence: [], truncated: false };
    return new Response(JSON.stringify(data));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

it.each(["mode", "snapshot"])(
  "clears old answers and clarification when changing %s",
  async (change) => {
    const fetcher = setup();
    render(<App />);
    await userEvent.selectOptions(
      await screen.findByLabelText("演示方式"),
      "fixture_model",
    );
    await userEvent.type(screen.getByLabelText("调查问题"), "同名主体持股");
    await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
    await screen.findByText("旧答案");
    await userEvent.selectOptions(
      screen.getByLabelText("确认「同名主体」对应主体"),
      "e",
    );
    if (change === "mode")
      await userEvent.selectOptions(
        screen.getByLabelText("演示方式"),
        "fixture",
      );
    else {
      await userEvent.selectOptions(
        screen.getByLabelText("资料集快照"),
        "reviewed",
      );
      expect(screen.queryByLabelText("演示方式")).not.toBeInTheDocument();
      expect(
        screen.queryByText(/软件测试模式，数据为虚构/),
      ).not.toBeInTheDocument();
    }
    expect(screen.queryByText("旧答案")).not.toBeInTheDocument();
    expect(
      screen.queryByLabelText("确认「同名主体」对应主体"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "导出 JSON" }),
    ).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "开始调查" }));
    const calls = fetcher.mock.calls.filter(
      ([url]) => url === "/api/investigations",
    );
    const body = JSON.parse(calls[1][1]?.body as string);
    expect(body).toEqual({
      question: "同名主体持股",
      snapshot_id: change === "mode" ? "fixture" : "reviewed",
      mode: change === "mode" ? "fixture" : "live",
    });
  },
);

it("resets to deterministic demo when returning to a fixture snapshot", async () => {
  setup();
  render(<App />);
  await userEvent.selectOptions(
    await screen.findByLabelText("演示方式"),
    "fixture_model",
  );
  await userEvent.selectOptions(
    screen.getByLabelText("资料集快照"),
    "reviewed",
  );
  await userEvent.selectOptions(screen.getByLabelText("资料集快照"), "fixture");
  expect(screen.getByLabelText("演示方式")).toHaveValue("fixture");
});

it("clears a browsed graph when changing demonstration mode", async () => {
  setup();
  render(<App />);
  await screen.findByRole("option", { name: /同名主体/ });
  await userEvent.click(screen.getByRole("button", { name: "浏览主体关系" }));
  await screen.findByRole("heading", { name: "资料关系浏览" });
  await userEvent.selectOptions(
    screen.getByLabelText("演示方式"),
    "fixture_model",
  );
  expect(
    screen.getByRole("heading", { name: "等待新的调查" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("heading", { name: "关系路径" }),
  ).not.toBeInTheDocument();
});
