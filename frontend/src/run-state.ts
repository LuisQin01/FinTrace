import type { Run } from "./types";
export const isActive = (status?: string) =>
  ["queued", "running", "cancelling"].includes(status ?? "");
export function mergeRun(current: Run | null, incoming: Run): Run {
  if (
    current &&
    (current.run_id !== incoming.run_id ||
      !isActive(current.status) ||
      incoming.revision < current.revision)
  )
    return current;
  return incoming;
}
