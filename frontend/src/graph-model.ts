import type { ElementDefinition } from "cytoscape";
import type { Entity, Assertion } from "./types";
export function graphElements(
  entities: Entity[],
  assertions: Assertion[],
): ElementDefinition[] {
  const names = new Map(entities.map((e) => [e.id, e.canonical_name]));
  const ids = new Set(assertions.flatMap((a) => [a.subject_id, a.object_id]));
  if (!ids.size) entities.forEach((e) => ids.add(e.id));
  return [
    ...[...ids].map((id) => ({
      data: { id: `entity:${id}`, label: names.get(id) ?? id },
    })),
    ...assertions.map((a) => ({
      data: {
        id: `assertion:${a.id}`,
        source: `entity:${a.subject_id}`,
        target: `entity:${a.object_id}`,
        assertionId: a.id,
        label:
          (
            {
              DIRECT_EQUITY: "直接持股",
              DISCLOSED_CONTROL: "披露控制",
              BRAND_OWNER: "品牌归属",
            } as Record<string, string>
          )[a.predicate] ?? a.predicate,
      },
    })),
  ];
}
