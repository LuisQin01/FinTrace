import { it, expect } from "vitest";
import * as state from "./run-state";
it("keeps a cancelled run terminal when a delayed completion arrives", () => {
  expect(state).toHaveProperty("mergeRun");
  const cancelled = {
    run_id: "r1",
    status: "cancelled",
    revision: 3,
    events: [],
    result: null,
  };
  expect(
    state.mergeRun(cancelled, {
      ...cancelled,
      status: "completed",
      revision: 4,
    }),
  ).toEqual(cancelled);
});
