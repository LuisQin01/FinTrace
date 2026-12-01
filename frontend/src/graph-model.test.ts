import { it, expect } from "vitest";
import cytoscape from "cytoscape";
import * as model from "./graph-model";
it("preserves assertion direction and identity in Cytoscape, including parallel disclosures", () => {
  expect(model).toHaveProperty("graphElements");
  const entities = [
    { id: "e1", canonical_name: "甲", entity_type: "company" },
    { id: "e2", canonical_name: "乙", entity_type: "company" },
  ];
  const assertions = [
    { id: "a1", subject_id: "e1", object_id: "e2", predicate: "DIRECT_EQUITY" },
    {
      id: "a2",
      subject_id: "e1",
      object_id: "e2",
      predicate: "DISCLOSED_CONTROL",
    },
  ];
  const cy = cytoscape({
    headless: true,
    elements: model.graphElements(entities, assertions),
  });
  expect(cy.edges()).toHaveLength(2);
  expect(cy.getElementById("assertion:a1").source().id()).toBe("entity:e1");
  expect(cy.getElementById("assertion:a1").target().id()).toBe("entity:e2");
  expect(cy.getElementById("assertion:a2").data("assertionId")).toBe("a2");
  cy.destroy();
});
