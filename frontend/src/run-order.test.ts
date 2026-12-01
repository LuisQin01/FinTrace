import { it, expect } from "vitest";
import { mergeRun } from "./run-state";
it("rejects older revisions and responses belonging to another investigation", () => {
  const current = {
    run_id: "new",
    status: "running",
    revision: 5,
    events: [],
    result: null,
  };
  expect(mergeRun(current, { ...current, revision: 4 })).toEqual(current);
  expect(mergeRun(current, { ...current, run_id: "old", revision: 9 })).toEqual(
    current,
  );
});
