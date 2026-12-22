import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { AuditEquityPoint } from '@workspace/api-client-react';

const SERIES = [
  { key: 'afterCosts', label: 'After costs', color: '#2f9e78', dash: undefined },
  { key: 'beforeCosts', label: 'Before costs', color: '#c98a2b', dash: '5 4' },
] as const;

const money = (n: number) => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 }).format(n);
const axisMoney = (n: number) => new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 }).format(n);
const TWO_WEEKS = 14 * 86_400_000;
const tick = (t: number, span: number) => new Date(t).toLocaleString([], span < TWO_WEEKS ? { month: 'short', day: 'numeric', hour: '2-digit' } : { month: 'short', day: 'numeric', year: 'numeric' });
const minute = (t: string | number) => new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

export function AuditChart({ points, start }: { points: AuditEquityPoint[]; start: number }) {
  const data = points.map((p) => ({ ...p, time: new Date(p.timestamp).getTime() }));
  const span = data.length ? data[data.length - 1].time - data[0].time : 0;
  return <div data-testid="chart-trade-audit">
    <div className="mb-3 flex flex-wrap gap-4 text-[10px] text-slate-400">
      {SERIES.map((s) => <span key={s.key} className="inline-flex items-center gap-2">
        <svg width="18" height="4" aria-hidden="true"><line x1="0" x2="18" y1="2" y2="2" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash} /></svg>{s.label}
      </span>)}
      <span className="inline-flex items-center gap-2"><svg width="18" height="4" aria-hidden="true"><line x1="0" x2="18" y1="2" y2="2" stroke="#64748b" strokeWidth="1" strokeDasharray="2 4" /></svg>Starting balance</span>
    </div>
    <div className="h-[260px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <CartesianGrid stroke="#29313b" vertical={false} />
          <XAxis dataKey="time" type="number" scale="time" domain={['dataMin', 'dataMax']} tickFormatter={(t: number) => tick(t, span)} minTickGap={56} stroke="#303741" tick={{ fill: '#94a3b8', fontSize: 10 }} />
          <YAxis domain={['auto', 'auto']} tickFormatter={axisMoney} width={56} stroke="#303741" tick={{ fill: '#94a3b8', fontSize: 10 }} />
          <ReferenceLine y={start} stroke="#64748b" strokeDasharray="2 4" />
          <Tooltip cursor={{ stroke: '#64748b' }} content={({ active, payload }) => {
            const point = payload?.[0]?.payload as AuditEquityPoint | undefined;
            if (!active || !point) return null;
            return <div className="rounded border border-border bg-[#101319] px-3 py-2 text-[10px] text-slate-400 shadow-lg">
              <div className="mb-1.5">{minute(point.timestamp)}</div>
              {SERIES.map((s) => <div key={s.key} className="flex items-center gap-2">
                <span className="h-0.5 w-3" style={{ background: s.color }} /><span className="mono text-slate-100">{money(point[s.key])}</span><span>{s.label.toLowerCase()}</span>
              </div>)}
            </div>;
          }} />
          {SERIES.map((s) => <Line key={s.key} dataKey={s.key} name={s.label} type="stepAfter" stroke={s.color} strokeWidth={2} strokeDasharray={s.dash} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer>
    </div>
    <details className="mt-3 text-[10px] text-slate-400">
      <summary className="cursor-pointer hover:text-slate-200">Show as a table</summary>
      <div className="mt-2 max-h-56 overflow-auto rounded border border-border"><table className="w-full text-left">
        <thead className="sticky top-0 bg-[#101319]"><tr>{['Closed', 'After costs', 'Before costs'].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}</tr></thead>
        <tbody>{points.map((p, i) => <tr key={i} className="border-t border-border/70"><td className="px-3 py-1.5">{minute(p.timestamp)}</td><td className="mono px-3 py-1.5 text-slate-200">{money(p.afterCosts)}</td><td className="mono px-3 py-1.5">{money(p.beforeCosts)}</td></tr>)}</tbody>
      </table></div>
    </details>
  </div>;
}
