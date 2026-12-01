import { describe, it, expect, vi } from "vitest";
import * as api from "./api";
describe("HTTP contract", () => {
  it("exports fixture_model JSON byte-for-byte without rewriting model or dataset provenance", async () => {
    const raw =
      '{"mode":"fixture_model","dataset_kind":"fixture","model_execution":"remote","model":"provider/actual-model","usage":{"model_calls":4,"tool_calls":2}}\n';
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(raw, {
            headers: { "Content-Type": "application/json" },
          }),
        ),
    );
    const blob = await api.requestExport("model-run", "json");
    const text = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = reject;
      reader.readAsText(blob);
    });
    expect(text).toBe(raw);
  });
  it("downloads the server export unchanged and preserves incomplete-run errors", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(
        new Response("# 服务端完整报告\n", {
          headers: { "Content-Type": "text/markdown" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            error: {
              code: "result_not_complete",
              message: "调查未完成",
              retryable: false,
            },
          }),
          { status: 409 },
        ),
      );
    vi.stubGlobal("fetch", fetcher);
    expect(api).toHaveProperty("requestExport");
    const blob = await api.requestExport("r/id", "md");
    const text = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = reject;
      reader.readAsText(blob);
    });
    expect(text).toBe("# 服务端完整报告\n");
    expect(fetcher.mock.calls[0][0]).toBe(
      "/api/investigations/r%2Fid/export?format=md",
    );
    await expect(api.requestExport("r/id", "json")).rejects.toMatchObject({
      code: "result_not_complete",
      status: 409,
    });
  });
  it("preserves structured API errors for actionable messages", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: {
              code: "MODEL_NOT_CONFIGURED",
              message: "请配置模型",
              retryable: false,
            },
          }),
          { status: 409 },
        ),
      ),
    );
    expect(api).toHaveProperty("request");
    await expect(api.request("/health")).rejects.toMatchObject({
      code: "MODEL_NOT_CONFIGURED",
      message: "请配置模型",
      retryable: false,
      status: 409,
    });
  });
});
