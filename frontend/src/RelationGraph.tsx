import { useEffect, useRef, useState } from "react";
import type { Core } from "cytoscape";
import { graphElements } from "./graph-model";
import type { Assertion, Entity } from "./types";
export default function RelationGraph({
  entities,
  assertions,
  selected,
  onSelect,
}: {
  entities: Entity[];
  assertions: Assertion[];
  selected: string;
  onSelect: (id: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const graph = useRef<Core | null>(null);
  const callback = useRef(onSelect);
  callback.current = onSelect;
  const [error, setError] = useState("");
  useEffect(() => {
    if (!host.current || typeof ResizeObserver === "undefined") return;
    let active = true;
    let observer: ResizeObserver | undefined;
    import("cytoscape")
      .then(({ default: cytoscape }) => {
        if (!active || !host.current) return;
        const cy = cytoscape({
          container: host.current,
          elements: graphElements(entities, assertions),
          layout: {
            name: "breadthfirst",
            directed: true,
            padding: 45,
            spacingFactor: 3,
            transform: (_node, position) => ({ x: position.y, y: position.x }),
          },
          minZoom: 0.25,
          maxZoom: 2,
          wheelSensitivity: 0.2,
          style: [
            {
              selector: "node",
              style: {
                label: "data(label)",
                "background-color": "#fff",
                "border-width": 2,
                "border-color": "#426680",
                color: "#233e53",
                width: 110,
                height: 44,
                shape: "round-rectangle",
                "font-size": 12,
                "text-wrap": "wrap",
                "text-max-width": "100px",
                "text-valign": "center",
                "text-halign": "center",
              },
            },
            {
              selector: "edge",
              style: {
                label: "data(label)",
                "target-arrow-shape": "triangle",
                "curve-style": "bezier",
                "control-point-step-size": 80,
                width: 2,
                "line-color": "#a3b5c2",
                "target-arrow-color": "#a3b5c2",
                "font-size": 11,
                color: "#526d82",
                "text-background-color": "#f5f8fa",
                "text-background-opacity": 1,
                "text-background-padding": "3px",
              },
            },
            {
              selector: ".highlight",
              style: {
                "line-color": "#155f8a",
                "target-arrow-color": "#155f8a",
                width: 4,
                color: "#155f8a",
              },
            },
          ],
        });
        graph.current = cy;
        cy.on("tap", "edge", (event) =>
          callback.current(event.target.data("assertionId")),
        );
        observer = new ResizeObserver(() => {
          cy.resize();
          cy.fit(undefined, 45);
        });
        observer.observe(host.current);
      })
      .catch(() => {
        if (active) setError("图形暂不可用，请使用下方文字路径。");
      });
    return () => {
      active = false;
      observer?.disconnect();
      graph.current?.destroy();
      graph.current = null;
    };
  }, [entities, assertions]);
  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.elements().removeClass("highlight");
    if (selected)
      cy.getElementById(`assertion:${selected}`).addClass("highlight");
  }, [selected]);
  return (
    <div className="graph-wrap">
      <div className="graph-toolbar">
        <span>关系示意图 · 点击连线定位证据</span>
        <button onClick={() => graph.current?.fit(undefined, 45)}>
          适应画布
        </button>
      </div>
      {error && <p role="status">{error}</p>}
      <div
        className="graph-canvas"
        ref={host}
        role="img"
        aria-label="关系图，完整方向与证据操作见下方文字路径"
      />
      <p className="graph-caption">
        箭头表示披露关系方向；相同主体之间的不同断言独立保留。
      </p>
    </div>
  );
}
