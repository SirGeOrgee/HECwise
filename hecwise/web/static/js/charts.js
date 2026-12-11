// Small, dependency-free SVG charts following the data-viz method: thin marks, rounded
// data-ends anchored to the baseline, recessive axes, legend + tooltip + table view,
// categorical colours assigned to entities in a fixed order (validated reference palette).
import { html, useState, useRef } from "./lib.js";

export const SOURCE_META = {
  web: { label: "Web app", color: "var(--s1)" },
  cli: { label: "CLI", color: "var(--s2)" },
  eval: { label: "Evaluation", color: "var(--s3)" },
  test: { label: "Automated tests", color: "var(--s4)" },
  ingestion: { label: "Ingestion", color: "var(--s5)" },
};

// horizontal bars, one series: value label at the tip, row label in text ink
export function BarList({ data, empty = "No data for this period.", max = 10, format = v => v.toLocaleString("en-US") }) {
  const rows = Object.entries(data || {}).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).slice(0, max);
  if (!rows.length) return html`<div class="muted small" style="padding:10px 0">${empty}</div>`;
  const top = rows[0][1];
  return html`<div class="bars">${rows.map(([k, v]) => html`<div class="bar-row" title=${`${k}: ${format(v)}`}>
    <span class="lbl">${k}</span><span class="track"><span class="fill" style=${`width:${Math.max(1.5, (v / top) * 100)}%`}></span></span>
    <span class="val">${format(v)}</span></div>`)}</div>`;
}

function niceMax(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}
const shortDay = d => { const [y, m, dd] = d.split("-"); return `${+dd}.${+m}.`; };

function TableView({ cols, rows }) {
  return html`<div class="table-wrap" style="max-height:240px;margin-top:8px"><table class="table"><thead><tr>${cols.map(c => html`<th class=${c.num ? "num" : ""}>${c.label}</th>`)}</tr></thead>
    <tbody>${rows.map(r => html`<tr>${cols.map(c => html`<td class=${c.num ? "num" : ""}>${c.fmt ? c.fmt(r[c.key]) : r[c.key]}</td>`)}</tr>`)}</tbody></table></div>`;
}

// stacked columns per day, series = traffic source (entity-bound colours)
export function StackedDays({ timeline, height = 200 }) {
  const [tip, setTip] = useState(null);
  const [table, setTable] = useState(false);
  const ref = useRef();
  if (!timeline || !timeline.length) return html`<div class="empty" style="padding:30px"><b>No activity in this period</b>Data appears here once HECwise is used.</div>`;
  const series = Object.keys(SOURCE_META).filter(s => timeline.some(d => d.turns[s]));
  const W = 640, H = height, L = 34, B = 22, T = 8;
  const totals = timeline.map(d => series.reduce((a, s) => a + (d.turns[s] || 0), 0));
  const ymax = niceMax(Math.max(...totals));
  const band = (W - L) / timeline.length;
  const bw = Math.min(24, band * 0.6);
  const y = v => T + (H - T - B) * (1 - v / ymax);
  const ticks = [0, ymax / 2, ymax];
  return html`<div class="chart-wrap" ref=${ref}>
    <div class="legend-row">${series.map(s => html`<span><i style=${`background:${SOURCE_META[s].color}`}></i>${SOURCE_META[s].label}</span>`)}
      <a href="javascript:void 0" style="margin-left:auto" onClick=${() => setTable(!table)}>${table ? "Chart" : "Table"}</a></div>
    ${table ? html`<${TableView} cols=${[{ key: "day", label: "Day" }, ...series.map(s => ({ key: s, label: SOURCE_META[s].label, num: true }))]}
        rows=${timeline.map(d => ({ day: d.day, ...Object.fromEntries(series.map(s => [s, d.turns[s] || 0])) }))} />`
    : html`<svg viewBox=${`0 0 ${W} ${H}`} role="img" aria-label="Answered questions per day, by traffic source" onMouseLeave=${() => setTip(null)}>
      ${ticks.map(t => html`<line x1=${L} x2=${W} y1=${y(t)} y2=${y(t)} stroke=${t === 0 ? "var(--axis)" : "var(--grid)"} stroke-width="1" />
        <text x=${L - 6} y=${y(t) + 4} text-anchor="end" font-size="11" fill="var(--ink-3)">${Math.round(t)}</text>`)}
      ${timeline.map((d, i) => {
        const cx = L + band * i + band / 2;
        let acc = 0;
        const segs = series.filter(s => d.turns[s]).map((s, k, arr) => {
          const v = d.turns[s]; const y0 = y(acc), y1 = y(acc + v); acc += v;
          const top = k === arr.length - 1;
          const hgt = Math.max(1, y0 - y1 - (top ? 0 : 2));
          return top ? html`<path d=${`M${cx - bw / 2},${y0} V${y0 - hgt + 4} q0,-4 4,-4 H${cx + bw / 2 - 4} q4,0 4,4 V${y0} Z`} fill=${SOURCE_META[s].color} />`
            : html`<rect x=${cx - bw / 2} y=${y0 - hgt} width=${bw} height=${hgt} fill=${SOURCE_META[s].color} />`;
        });
        const showLabel = timeline.length <= 14 || i % Math.ceil(timeline.length / 10) === 0;
        return html`<g onMouseMove=${e => { const r = ref.current.getBoundingClientRect(); setTip({ x: e.clientX - r.left, y: e.clientY - r.top, d }); }}>
          <rect x=${cx - band / 2} y=${T} width=${band} height=${H - T - B} fill="transparent" />
          ${segs}
          ${showLabel && html`<text x=${cx} y=${H - 6} text-anchor="middle" font-size="11" fill="var(--ink-3)">${shortDay(d.day)}</text>`}</g>`;
      })}
    </svg>`}
    ${tip && !table && html`<div class="chart-tip" style=${`left:${Math.min(tip.x + 12, 460)}px;top:${tip.y - 10}px`}>
      <div class="muted">${tip.d.day}</div>
      ${series.filter(s => tip.d.turns[s]).map(s => html`<div class="row"><span class="key" style=${`background:${SOURCE_META[s].color}`}></span><b>${tip.d.turns[s]}</b><span class="muted">${SOURCE_META[s].label}</span></div>`)}
    </div>`}
  </div>`;
}

// single-series line per day with crosshair
export function LineDays({ points, label, format = v => v, height = 180 }) {
  const [hover, setHover] = useState(null);
  const [table, setTable] = useState(false);
  const pts = (points || []).filter(p => p.v != null);
  if (!pts.length) return html`<div class="empty" style="padding:30px"><b>No data in this period</b></div>`;
  const W = 640, H = height, L = 40, B = 22, T = 10, R = 10;
  const ymax = niceMax(Math.max(...pts.map(p => p.v)));
  const x = i => pts.length === 1 ? (L + W - R) / 2 : L + (W - L - R) * i / (pts.length - 1);
  const y = v => T + (H - T - B) * (1 - v / ymax);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.v)}`).join(" ");
  const area = d + ` L${x(pts.length - 1)},${y(0)} L${x(0)},${y(0)} Z`;
  return html`<div class="chart-wrap">
    <div class="legend-row"><span class="muted">${label}</span><a href="javascript:void 0" style="margin-left:auto" onClick=${() => setTable(!table)}>${table ? "Chart" : "Table"}</a></div>
    ${table ? html`<${TableView} cols=${[{ key: "day", label: "Day" }, { key: "v", label, num: true, fmt: format }]} rows=${pts} />`
    : html`<svg viewBox=${`0 0 ${W} ${H}`} role="img" aria-label=${label}
      onMouseMove=${e => { const r = e.currentTarget.getBoundingClientRect(); const px = (e.clientX - r.left) / r.width * W;
        let best = 0; pts.forEach((p, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; }); setHover(best); }}
      onMouseLeave=${() => setHover(null)}>
      ${[0, ymax / 2, ymax].map(t => html`<line x1=${L} x2=${W - R} y1=${y(t)} y2=${y(t)} stroke=${t === 0 ? "var(--axis)" : "var(--grid)"} />
        <text x=${L - 6} y=${y(t) + 4} text-anchor="end" font-size="11" fill="var(--ink-3)">${format(t)}</text>`)}
      <path d=${area} fill="var(--s1)" opacity="0.1" />
      <path d=${d} fill="none" stroke="var(--s1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
      ${pts.map((p, i) => (pts.length <= 14 || i % Math.ceil(pts.length / 10) === 0) && html`<text x=${x(i)} y=${H - 6} text-anchor="middle" font-size="11" fill="var(--ink-3)">${shortDay(p.day)}</text>`)}
      <circle cx=${x(pts.length - 1)} cy=${y(pts[pts.length - 1].v)} r="4" fill="var(--s1)" stroke="var(--chart-surface)" stroke-width="2" />
      ${hover != null && html`<line x1=${x(hover)} x2=${x(hover)} y1=${T} y2=${H - B} stroke="var(--axis)" />
        <circle cx=${x(hover)} cy=${y(pts[hover].v)} r="4.5" fill="var(--s1)" stroke="var(--chart-surface)" stroke-width="2" />
        <g transform=${`translate(${Math.min(x(hover) + 8, W - 130)} ${T + 4})`}><rect width="122" height="38" rx="6" fill="var(--surface)" stroke="var(--line)" />
          <text x="10" y="16" font-size="11" fill="var(--ink-3)">${pts[hover].day}</text>
          <text x="10" y="31" font-size="12.5" font-weight="600" fill="var(--ink)">${format(pts[hover].v)}</text></g>`}
    </svg>`}
  </div>`;
}

// proportion bar for a few categories (e.g. answer quality) with legend
export function Proportion({ parts }) {
  const total = parts.reduce((a, p) => a + p.v, 0);
  if (!total) return html`<div class="muted small">No data for this period.</div>`;
  return html`<div>
    <div style="display:flex;height:14px;gap:2px;border-radius:4px;overflow:hidden;margin-bottom:10px">
      ${parts.filter(p => p.v).map(p => html`<span title=${`${p.label}: ${p.v}`} style=${`flex:${p.v};background:${p.color}`}></span>`)}</div>
    <div class="legend-row" style="margin:0">${parts.filter(p => p.v).map(p => html`<span><i style=${`background:${p.color}`}></i>${p.label} <b class="tnum">${p.v}</b></span>`)}</div>
  </div>`;
}
