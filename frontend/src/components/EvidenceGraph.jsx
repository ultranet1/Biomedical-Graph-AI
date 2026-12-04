import { useEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D from "react-force-graph-2d";
import { ALERT, ENTITY, colorOf } from "../entities.js";

const REDUCED_MOTION = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

function useSize(ref) {
  const [size, setSize] = useState({ width: 400, height: 360 });
  useEffect(() => {
    if (!ref.current) return undefined;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize({ width: Math.max(240, Math.floor(width)), height: Math.max(240, Math.floor(height)) });
    });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [ref]);
  return size;
}

function linkLabel(link) {
  const extra = link.severity || link.level || link.line || link.dose || link.status;
  return extra ? `${link.type.replaceAll("_", " ").toLowerCase()} (${extra})` : link.type.replaceAll("_", " ").toLowerCase();
}

export default function EvidenceGraph({ graph, onNodeClick, emptyText }) {
  const wrapRef = useRef(null);
  const fgRef = useRef(null);
  const { width, height } = useSize(wrapRef);
  const [hover, setHover] = useState(null);

  // ForceGraph mutates its input, so give it copies
  const data = useMemo(() => {
    const nodes = (graph?.nodes || []).map((n) => ({ ...n }));
    const ids = new Set(nodes.map((n) => n.id));
    const links = (graph?.links || []).filter((l) => ids.has(l.source) && ids.has(l.target)).map((l) => ({ ...l }));
    return { nodes, links };
  }, [graph]);

  const neighbours = useMemo(() => {
    if (!hover) return null;
    const set = new Set([hover.id]);
    data.links.forEach((l) => {
      const s = typeof l.source === "object" ? l.source.id : l.source;
      const t = typeof l.target === "object" ? l.target.id : l.target;
      if (s === hover.id) set.add(t);
      if (t === hover.id) set.add(s);
    });
    return set;
  }, [hover, data]);

  useEffect(() => {
    const fg = fgRef.current;
    if (!fg || !data.nodes.length) return undefined;
    fg.d3Force("charge").strength(-160);
    fg.d3Force("link").distance(60);
    const t = setTimeout(() => fg.zoomToFit(REDUCED_MOTION ? 0 : 400, 36), 500);
    return () => clearTimeout(t);
  }, [data]);

  const present = useMemo(() => new Set(data.nodes.map((n) => n.label)), [data]);

  return (
    <div className="graph">
      <div className="graph__canvas" ref={wrapRef}>
        {data.nodes.length === 0 ? (
          <p className="graph__empty">{emptyText}</p>
        ) : (
          <ForceGraph2D
            ref={fgRef}
            graphData={data}
            width={width}
            height={height}
            backgroundColor="rgba(0,0,0,0)"
            cooldownTicks={REDUCED_MOTION ? 0 : 120}
            warmupTicks={REDUCED_MOTION ? 120 : 0}
            nodeRelSize={5}
            linkColor={(l) => (l.alert ? ALERT : "rgba(20,35,58,0.28)")}
            linkWidth={(l) => (l.alert ? 2 : 1)}
            linkLineDash={(l) => (l.type === "CONTRAINDICATED_IN" ? [4, 3] : null)}
            linkDirectionalArrowLength={3.5}
            linkDirectionalArrowRelPos={0.92}
            linkLabel={linkLabel}
            nodeLabel={(n) => `${n.name} (${ENTITY[n.label]?.noun || n.label})`}
            onNodeHover={setHover}
            onNodeClick={(n) => onNodeClick?.(n)}
            nodeCanvasObject={(node, ctx, scale) => {
              const dim = neighbours && !neighbours.has(node.id);
              const r = node.highlight ? 7 : 5;
              ctx.globalAlpha = dim ? 0.2 : 1;
              ctx.beginPath();
              ctx.arc(node.x, node.y, r, 0, 2 * Math.PI);
              ctx.fillStyle = colorOf(node.label);
              ctx.fill();
              if (node.highlight || node.flag === "avoid") {
                ctx.lineWidth = 2 / scale + 0.6;
                ctx.strokeStyle = node.flag === "avoid" ? ALERT : "#14233A";
                ctx.stroke();
              }
              const fontSize = Math.max(11 / scale, 2.2);
              if (scale > 0.7 || node.highlight || hover?.id === node.id) {
                ctx.font = `${node.highlight ? 600 : 400} ${fontSize}px "Public Sans", system-ui, sans-serif`;
                ctx.textAlign = "center";
                ctx.textBaseline = "top";
                ctx.fillStyle = "#14233A";
                ctx.fillText(node.name, node.x, node.y + r + 2 / scale);
              }
              ctx.globalAlpha = 1;
            }}
            nodePointerAreaPaint={(node, color, ctx) => {
              ctx.fillStyle = color;
              ctx.beginPath();
              ctx.arc(node.x, node.y, 9, 0, 2 * Math.PI);
              ctx.fill();
            }}
          />
        )}
      </div>
      <ul className="legend" aria-label="Graph legend">
        {Object.entries(ENTITY)
          .filter(([label]) => present.has(label) || !data.nodes.length)
          .map(([label, e]) => (
            <li key={label}>
              <span className="legend__dot" style={{ background: e.color }} />
              {e.noun}
            </li>
          ))}
        <li>
          <span className="legend__line" />
          Safety alert
        </li>
      </ul>
    </div>
  );
}
