// JobDots — the experts, live. One map that is also the workflow: Find → Route → Prepare →
// Reach out → Apply. Each expert's avatar carries its state; an edge lights up when work passes
// along it (a hand-off in the last few minutes, or the expert it leads to is working now).
// Beside it, the step stream; below, the gauges. "How it works" explains each stage for new users.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import api from '../lib/api';
import { ExpertAvatar } from '../components/experts/ExpertAvatar';
import { useRoster } from './api';
import { expertName, when } from './cards';

interface Flow { from: string; to: string; status: string; at: string; company: string | null }
interface StreamStep { id: number; at: string; agent: string; kind: string; summary: string; case_id: string | null; company: string | null }
interface Gauges {
  tokens_day: number; tokens_hour: number; steps_hour: number; working: number; waiting: number; finished_hour: number; failed_hour: number;
  models: { model: string; calls: number; tokens: number }[]; spend: { usd_used: number; usd_limit: number } | null;
}
interface Live { flows: Flow[]; stream: StreamStep[]; gauges: Gauges; at: string }

// Workflow positions in a 1000 × 660 box (stage columns left to right).
const W = 1000, H = 660;
const NODES: Record<string, [number, number]> = {
  scout: [90, 230], inbox: [90, 470],
  supervisor: [300, 350],
  researcher: [520, 95], comp_analyst: [520, 220], recon: [520, 345], tailor: [520, 470], interview_buddy: [520, 595],
  email_outreach: [735, 140], connector: [735, 265], dm_outreach: [735, 390], reviewer: [735, 560],
  answerer: [920, 230], applicant: [920, 400],
};
const STAGES: [string, number, string][] = [
  ['Find', 90, 'Scout searches the web, your boards and job sources every morning and scores each job. Inbox reads replies to your outreach.'],
  ['Route', 300, 'Supervisor opens a case for each strong match and hands it to the right expert, one step at a time.'],
  ['Prepare', 520, 'Researcher writes a cited company brief, Comp Analyst finds the pay, Recon finds the people, Tailor tailors your resume, Interview Buddy preps you.'],
  ['Reach out', 735, 'Email Outreach, Connector and DM Outreach draft messages. Reviewer checks every draft; nothing is sent until you approve it.'],
  ['Apply', 920, 'In the side panel, Answerer answers the form questions and Applicant fills the form. You submit.'],
];
const EDGES: [string, string][] = [
  ['scout', 'supervisor'], ['inbox', 'supervisor'],
  ...['researcher', 'comp_analyst', 'recon', 'tailor', 'interview_buddy', 'email_outreach', 'connector', 'dm_outreach'].map(t => ['supervisor', t] as [string, string]),
  ['email_outreach', 'reviewer'], ['connector', 'reviewer'], ['dm_outreach', 'reviewer'], ['answerer', 'applicant'],
];
const KIND: Record<string, string> = { tool: 'Tool', llm: 'Model', note: 'Note', artifact: 'Saved', blocked: 'Blocked', error: 'Error', handoff: 'Hand-off' };
const HOT_MS = 3 * 60_000;

function path([x1, y1]: [number, number], [x2, y2]: [number, number]) {
  const r = 30, a = x2 >= x1 ? 1 : -1;
  if (x1 === x2) return `M ${x1} ${y1 + r} L ${x2} ${y2 - r}`;
  const sx = x1 + r * a, ex = x2 - r * a, mid = (sx + ex) / 2;
  return `M ${sx} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${ex} ${y2}`;
}

function useLive() {
  const [stream, setStream] = useState<StreamStep[]>([]);
  const last = useRef(0);
  const q = useQuery({
    queryKey: ['jd', 'live'], refetchInterval: 2000,
    queryFn: async () => {
      const d = await api.get<Live>(`/dashboard/live?after=${last.current}`);
      if (d.stream.length) {
        last.current = d.stream[d.stream.length - 1].id;
        setStream(s => [...s, ...d.stream].slice(-200));
      }
      return d;
    },
  });
  return { live: q.data, stream, error: q.error as Error | null };
}

function Map({ flows, how }: { flows: Flow[]; how: boolean }) {
  const roster = useRoster();
  const byId = useMemo(() => Object.fromEntries((roster.data ?? []).map(e => [e.id, e])), [roster.data]);
  const now = Date.now();
  const hot = new Set(flows.filter(f => now - new Date(f.at).getTime() < HOT_MS).map(f => `${f.from}>${f.to}`));
  const working = (id: string) => byId[id]?.state === 'working' || byId[id]?.state === 'acknowledged';
  const on = ([a, b]: [string, string]) => hot.has(`${a}>${b}`) || hot.has(`${b}>${a}`) || (working(b) && (a === 'supervisor' || working(a)));
  const live = EDGES.filter(on).length;
  return (
    <div className="jd-map-scroll">
      <div className="jd-map" style={{ aspectRatio: `${W} / ${H}` }}>
        <svg viewBox={`0 0 ${W} ${H}`} className="jd-map-edges" aria-hidden="true">
          {STAGES.map(([label, x]) => <text key={label} x={x} y={26} textAnchor="middle" className="jd-map-stage">{label}</text>)}
          {EDGES.map(e => <path key={e.join('>')} d={path(NODES[e[0]], NODES[e[1]])} className={on(e) ? 'jd-edge jd-edge-on' : 'jd-edge'} />)}
        </svg>
        {Object.entries(NODES).map(([id, [x, y]]) => {
          const e = byId[id];
          if (!e) return null;
          const line = e.approvals ? `${e.approvals} to approve` : e.state === 'working' ? e.step || 'Working' : e.step || e.role;
          return (
            <Link key={id} to={`/experts/${id}`} className="jd-node" data-state={e.state} style={{ left: `${(x / W) * 100}%`, top: `${(y / H) * 100}%` }}
              title={how ? e.role : line}>
              <ExpertAvatar expert={id} name={e.name} state={e.state} step={e.step} approvals={e.approvals} size={38} />
              <strong>{e.name}</strong>
              <small>{how ? e.role : line}</small>
            </Link>
          );
        })}
      </div>
      <p className="jd-sr" aria-live="polite">{live ? `${live} hand-off${live === 1 ? '' : 's'} active` : 'No hand-offs right now'}</p>
    </div>
  );
}

function Stream({ steps }: { steps: StreamStep[] }) {
  const [paused, setPaused] = useState(false);
  const [who, setWho] = useState('');
  const box = useRef<HTMLOListElement>(null);
  const shown = steps.filter(s => !who || s.agent === who);
  useEffect(() => { if (!paused && box.current) box.current.scrollTop = box.current.scrollHeight; }, [shown.length, paused]);
  const agents = [...new Set(steps.map(s => s.agent))].sort();
  return (
    <section className="jd-stream" aria-labelledby="stream-title">
      <header><h3 id="stream-title">Live activity</h3>
        <select className="jd-stream-who" value={who} onChange={e => setWho(e.target.value)} aria-label="Show one expert">
          <option value="">Everyone</option>{agents.map(a => <option key={a} value={a}>{expertName(a)}</option>)}</select>
        <button className="jd-link" onClick={() => setPaused(!paused)} aria-pressed={paused}>{paused ? 'Resume' : 'Pause'}</button>
      </header>
      {shown.length === 0 ? <p className="jd-meta">Nothing yet. Steps appear here the moment an expert takes them.</p> :
        <ol ref={box} role="log" aria-live={paused ? 'off' : 'polite'}>{shown.map(s => (
          <li key={s.id} data-kind={s.kind}>
            <time dateTime={s.at}>{new Date(s.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</time>
            <span className="jd-stream-kind">{KIND[s.kind] ?? s.kind}</span>
            <span><strong>{expertName(s.agent)}</strong> {s.summary}{s.company && <span className="jd-meta"> · {s.company}</span>}</span>
          </li>))}</ol>}
    </section>
  );
}

function Gauge({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return <div className="jd-gauge"><span>{label}</span><strong>{value}</strong>{sub && <small>{sub}</small>}</div>;
}

const k = (n: number) => n >= 10_000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);

export function LiveAgents({ newcomer = false }: { newcomer?: boolean }) {
  const { live, stream, error } = useLive();
  const [how, setHow] = useState(newcomer);
  useEffect(() => { if (newcomer) setHow(true); }, [newcomer]);
  const g = live?.gauges;
  const recent = (live?.flows ?? []).slice(0, 4);
  return (
    <section className="jd-live" aria-labelledby="live-title">
      <header className="jd-live-head">
        <h2 id="live-title">Your experts, live</h2>
        <button className={`jd-btn${how ? ' jd-on' : ''}`} aria-pressed={how} onClick={() => setHow(!how)}>How it works</button>
      </header>
      {error && <p className="jd-note jd-warn" role="alert">The live view couldn't refresh: {error.message}</p>}
      <div className="jd-live-grid">
        <div className="jd-live-main">
          <Map flows={live?.flows ?? []} how={how} />
          {how ? <ol className="jd-how">{STAGES.map(([label, , text]) => <li key={label}><strong>{label}</strong><p>{text}</p></li>)}</ol>
            : recent.length > 0 && <p className="jd-meta jd-handoffs">Latest hand-offs: {recent.map((f, i) => <span key={i}>
                {i > 0 && '; '}{expertName(f.from)} to {expertName(f.to)}{f.company ? ` on ${f.company}` : ''} {when(f.at)}</span>)}</p>}
        </div>
        <Stream steps={stream} />
      </div>
      {g && <div className="jd-gauges">
        <Gauge label="Tokens, last 24 h" value={k(g.tokens_day)} sub={`${k(g.tokens_hour)} this hour`} />
        <Gauge label="Model spend this month" value={g.spend ? `$${g.spend.usd_used.toFixed(2)}` : 'Not tracked'} sub={g.spend ? `of $${g.spend.usd_limit} budget` : undefined} />
        <Gauge label="Runs" value={`${g.working} working`} sub={`${g.waiting} waiting · ${g.finished_hour} done, ${g.failed_hour} failed this hour`} />
        <div className="jd-gauge"><span>Models in use, 24 h</span>
          {g.models.length ? <ul>{g.models.map(m => <li key={m.model}><code>{m.model.split('/').pop()}</code><small>{m.calls} calls · {k(m.tokens)} tokens</small></li>)}</ul>
            : <small>No model calls today</small>}</div>
      </div>}
    </section>
  );
}
