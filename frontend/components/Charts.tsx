"use client";

import { useRef, useState, type PointerEvent, type ReactNode } from "react";

/* Small SVG charts for the monitoring dashboard.
   Marks: columns <= 24px with 4px rounded tops, 2px lines, 8px end dots with a surface ring,
   hairline grid, one axis, hover/focus tooltips, and a table view under every chart. */

const W = 440; // default viewBox width; wide charts pass width={880} so text keeps its size
const H = 190;
const PAD = { top: 14, right: 44, bottom: 26, left: 52 };
const PLOT_H = H - PAD.top - PAD.bottom;
const plotW = (w: number) => w - PAD.left - PAD.right;

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const f = v / exp;
  const step = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return step * exp;
}

function shortDay(iso: string) {
  const d = new Date(`${iso}T00:00:00Z`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
}

type Tip = { x: number; y: number; content: ReactNode } | null;

function useTooltip(width = W) {
  const ref = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<Tip>(null);
  const show = (vx: number, vy: number, content: ReactNode) => {
    const el = ref.current;
    if (!el) return;
    const scale = el.clientWidth / width;
    setTip({ x: vx * scale, y: vy * scale, content });
  };
  return { ref, tip, show, hide: () => setTip(null) };
}

function Tooltip({ tip }: { tip: Tip }) {
  if (!tip) return null;
  return (
    <div className="tooltip" style={{ left: tip.x, top: tip.y }} role="status">
      {tip.content}
    </div>
  );
}

function Grid({ max, format, width = W }: { max: number; format: (v: number) => string; width?: number }) {
  const ticks = [0, 0.5, 1].map((f) => f * max);
  return (
    <g>
      {ticks.map((t) => {
        const y = PAD.top + PLOT_H - (t / max) * PLOT_H;
        return (
          <g key={t}>
            <line x1={PAD.left} x2={width - PAD.right} y1={y} y2={y} stroke={t === 0 ? "var(--axis)" : "var(--grid)"} strokeWidth={1} />
            <text x={PAD.left - 6} y={y + 3.5} textAnchor="end">
              {format(t)}
            </text>
          </g>
        );
      })}
    </g>
  );
}

function TableView({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <details className="table-view">
      <summary>View as table</summary>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>{head.map((h) => <th key={h}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function ColumnChart({
  data,
  format,
  tickFormat,
  valueName,
}: {
  data: { label: string; value: number }[];
  format: (v: number) => string;
  tickFormat?: (v: number) => string;
  valueName: string;
}) {
  const { ref, tip, show, hide } = useTooltip();
  if (!data.length) return <p className="empty">No data in this period yet.</p>;
  const max = niceMax(Math.max(...data.map((d) => d.value)));
  const band = plotW(W) / data.length;
  const bw = Math.min(24, Math.max(4, band - 2));
  const peak = data.reduce((a, b) => (b.value > a.value ? b : a), data[0]);
  return (
    <>
      <div className="chart" ref={ref} onPointerLeave={hide}>
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${valueName} per day`}>
          <Grid max={max} format={tickFormat ?? format} />
          {data.map((d, i) => {
            const h = Math.max(d.value > 0 ? 2 : 0, (d.value / max) * PLOT_H);
            const x = PAD.left + i * band + (band - bw) / 2;
            const y = PAD.top + PLOT_H - h;
            const r = Math.min(4, h / 2, bw / 2);
            const path = `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + bw - r} Q${x + bw},${y} ${x + bw},${y + r} V${y + h} Z`;
            const tipNode = (
              <>
                <strong>{format(d.value)}</strong>
                <div>{shortDay(d.label)}</div>
              </>
            );
            return (
              <g key={d.label}>
                {h > 0 && <path d={path} fill="var(--series-1)" />}
                <rect
                  x={PAD.left + i * band}
                  y={PAD.top}
                  width={band}
                  height={PLOT_H}
                  fill="transparent"
                  tabIndex={0}
                  aria-label={`${shortDay(d.label)}: ${format(d.value)}`}
                  onPointerMove={() => show(x + bw / 2, y, tipNode)}
                  onFocus={() => show(x + bw / 2, y, tipNode)}
                  onBlur={hide}
                />
                {d === peak && d.value > 0 && (
                  <text x={x + bw / 2} y={y - 5} textAnchor="middle" className="label-strong">
                    {format(d.value)}
                  </text>
                )}
              </g>
            );
          })}
          {data.length === 1 ? (
            <text x={PAD.left + band / 2} y={H - 6} textAnchor="middle">{shortDay(data[0].label)}</text>
          ) : (
            <>
              <text x={PAD.left} y={H - 6}>{shortDay(data[0].label)}</text>
              <text x={W - PAD.right} y={H - 6} textAnchor="end">{shortDay(data[data.length - 1].label)}</text>
            </>
          )}
        </svg>
        <Tooltip tip={tip} />
      </div>
      <TableView head={["Day", valueName]} rows={data.map((d) => [d.label, format(d.value)])} />
    </>
  );
}

export type LineSeries = { name: string; color: string; values: (number | null)[] };

export function LineChart({
  labels,
  series,
  format,
  max: fixedMax,
  labelFormat = shortDay,
  width = W,
}: {
  labels: string[];
  series: LineSeries[];
  format: (v: number) => string;
  max?: number;
  labelFormat?: (l: string) => string;
  width?: number;
}) {
  const { ref, tip, show, hide } = useTooltip(width);
  const PLOT_W = plotW(width);
  const [hover, setHover] = useState<number | null>(null);
  const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  if (!labels.length || !all.length) return <p className="empty">No data in this period yet.</p>;
  const max = fixedMax ?? niceMax(Math.max(...all));
  const xAt = (i: number) => PAD.left + (labels.length === 1 ? PLOT_W / 2 : (i / (labels.length - 1)) * PLOT_W);
  const yAt = (v: number) => PAD.top + PLOT_H - (v / max) * PLOT_H;

  const tipFor = (i: number) => (
    <>
      <div>{labelFormat(labels[i])}</div>
      {series.map((s) => (
        <div className="tt-row" key={s.name}>
          <span className="tt-key" style={{ background: s.color }} />
          <strong>{s.values[i] === null ? "–" : format(s.values[i] as number)}</strong>
          <span>{s.name}</span>
        </div>
      ))}
    </>
  );

  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const frac = (e.clientX - box.left) / box.width;
    const i = Math.max(0, Math.min(labels.length - 1, Math.round(frac * (labels.length - 1))));
    setHover(i);
    const firstVal = series.map((s) => s.values[i]).find((v) => v !== null) ?? 0;
    show(xAt(i), yAt(firstVal as number), tipFor(i));
  };

  return (
    <>
      {series.length > 1 && (
        <div className="legend">
          {series.map((s) => (
            <span key={s.name}>
              <i style={{ background: s.color }} />
              {s.name}
            </span>
          ))}
        </div>
      )}
      <div
        className="chart"
        ref={ref}
        onPointerLeave={() => {
          hide();
          setHover(null);
        }}
      >
        <svg viewBox={`0 0 ${width} ${H}`} role="img" aria-label={series.map((s) => s.name).join(" and ")}>
          <Grid max={max} format={format} width={width} />
          {hover !== null && (
            <line x1={xAt(hover)} x2={xAt(hover)} y1={PAD.top} y2={PAD.top + PLOT_H} stroke="var(--axis)" strokeWidth={1} />
          )}
          {series.map((s) => {
            const pts = s.values.map((v, i) => (v === null ? null : ([xAt(i), yAt(v)] as const)));
            const d = pts.reduce((acc, p, i) => {
              if (!p) return acc;
              const prev = i > 0 ? pts[i - 1] : null;
              return `${acc}${prev ? "L" : "M"}${p[0]},${p[1]} `;
            }, "");
            const lastIdx = s.values.map((v) => v !== null).lastIndexOf(true);
            const last = lastIdx >= 0 ? pts[lastIdx] : null;
            return (
              <g key={s.name}>
                <path d={d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
                {last && (
                  <>
                    <circle cx={last[0]} cy={last[1]} r={4} fill={s.color} stroke="var(--surface)" strokeWidth={2} />
                    <text x={last[0] + 7} y={last[1] + 3.5} className="label-strong">
                      {format(s.values[lastIdx] as number)}
                    </text>
                  </>
                )}
                {hover !== null && pts[hover] && (
                  <circle cx={pts[hover]![0]} cy={pts[hover]![1]} r={4} fill={s.color} stroke="var(--surface)" strokeWidth={2} />
                )}
              </g>
            );
          })}
          <text x={labels.length === 1 ? xAt(0) : PAD.left} y={H - 6} textAnchor={labels.length === 1 ? "middle" : "start"}>
            {labelFormat(labels[0])}
          </text>
          {labels.length > 1 && (
            <text x={width - PAD.right} y={H - 6} textAnchor="end">
              {labelFormat(labels[labels.length - 1])}
            </text>
          )}
          <rect
            x={PAD.left}
            y={PAD.top}
            width={PLOT_W}
            height={PLOT_H}
            fill="transparent"
            onPointerMove={onMove}
            tabIndex={0}
            aria-label="Chart data, use the table view for exact values"
            onFocus={() => {
              const i = labels.length - 1;
              setHover(i);
              show(xAt(i), PAD.top, tipFor(i));
            }}
            onBlur={() => {
              hide();
              setHover(null);
            }}
          />
        </svg>
        <Tooltip tip={tip} />
      </div>
      <TableView
        head={["", ...series.map((s) => s.name)]}
        rows={labels.map((l, i) => [labelFormat(l), ...series.map((s) => (s.values[i] === null ? "–" : format(s.values[i] as number)))])}
      />
    </>
  );
}

export function BarList({ data, valueName }: { data: { label: string; value: number }[]; valueName: string }) {
  const { ref, tip, show, hide } = useTooltip();
  if (!data.length) return <p className="empty">Nothing refused in this period.</p>;
  const max = Math.max(...data.map((d) => d.value));
  const rowH = 30;
  const labelW = 150;
  const height = data.length * rowH + 6;
  const barMax = W - labelW - 40;
  return (
    <>
      <div className="chart" ref={ref} onPointerLeave={hide}>
        <svg viewBox={`0 0 ${W} ${height}`} role="img" aria-label={valueName}>
          {data.map((d, i) => {
            const y = i * rowH + 6;
            const w = Math.max(2, (d.value / max) * barMax);
            const r = Math.min(4, w / 2);
            const path = `M${labelW},${y} H${labelW + w - r} Q${labelW + w},${y} ${labelW + w},${y + r} V${y + 18 - r} Q${labelW + w},${y + 18} ${labelW + w - r},${y + 18} H${labelW} Z`;
            const tipNode = (
              <>
                <strong>{d.value}</strong> <span>{d.label}</span>
              </>
            );
            return (
              <g key={d.label}>
                <text x={labelW - 8} y={y + 13} textAnchor="end">{d.label}</text>
                <path d={path} fill="var(--series-1)" />
                <text x={labelW + w + 6} y={y + 13} className="label-strong">{d.value}</text>
                <rect
                  x={0}
                  y={y - 4}
                  width={W}
                  height={rowH}
                  fill="transparent"
                  tabIndex={0}
                  aria-label={`${d.label}: ${d.value}`}
                  onPointerMove={() => show(labelW + w / 2, y, tipNode)}
                  onFocus={() => show(labelW + w / 2, y, tipNode)}
                  onBlur={hide}
                />
              </g>
            );
          })}
        </svg>
        <Tooltip tip={tip} />
      </div>
    </>
  );
}
