// JobDots — an expert's memory, its schedules and run history, and its model.
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../lib/api';
import { Chip, when } from './cards';

interface Memory { id: number; agent: string; text: string; source: 'you' | 'chat'; created_at: string }

export function MemoryPanel({ expert, name }: { expert: string; name: string }) {
  const qc = useQueryClient();
  const [q, setQ] = useState('');
  const [text, setText] = useState('');
  const [everyone, setEveryone] = useState(false);
  const list = useQuery({ queryKey: ['jd', 'memory', expert, q], queryFn: () => api.get<{ memories: Memory[] }>(`/experts/${expert}/memory?q=${encodeURIComponent(q)}`).then(r => r.memories) });
  const refresh = () => qc.invalidateQueries({ queryKey: ['jd', 'memory', expert] });
  const add = useMutation({ mutationFn: () => api.post(`/experts/${expert}/memory`, { text: text.trim(), everyone }), onSuccess: () => { setText(''); refresh(); } });
  const forget = useMutation({ mutationFn: (id: number) => api.delete(`/experts/${expert}/memory/${id}`), onSuccess: refresh });
  return (
    <div className="jd-panel">
      <p className="jd-lede">What {name} remembers about you. It reads these before every answer and every run. Tell it something lasting in chat
        ("always…", "never…", "I prefer…") and it saves it here too.</p>
      <form className="jd-mem-add" onSubmit={e => { e.preventDefault(); if (text.trim()) add.mutate(); }}>
        <input className="jd-input" value={text} maxLength={500} onChange={e => setText(e.target.value)} placeholder={`Something ${name} should remember`} aria-label="New memory" />
        <label className="jd-check"><input type="checkbox" checked={everyone} onChange={e => setEveryone(e.target.checked)} /> Every expert</label>
        <button className="jd-btn jd-primary" disabled={!text.trim() || add.isPending}>{add.isPending ? 'Saving…' : 'Remember'}</button>
      </form>
      {add.error && <p className="jd-note jd-warn" role="alert">{(add.error as Error).message}</p>}
      <input className="jd-input" value={q} onChange={e => setQ(e.target.value)} placeholder="Search memories" aria-label="Search memories" />
      {list.isLoading ? <p className="jd-meta">Reading memory…</p> : !list.data?.length ? <p className="jd-empty">{q ? 'No memory matches.' : `${name} doesn't remember anything about you yet.`}</p> :
        <ul className="jd-mem">{list.data.map(m => <li key={m.id}>
          <p>{m.text}</p>
          <span className="jd-meta">{m.agent ? '' : 'Every expert · '}{m.source === 'chat' ? 'from chat' : 'added by you'} · {when(m.created_at)}</span>
          <button className="jd-link" disabled={forget.isPending} onClick={() => forget.mutate(m.id)}>Forget</button>
        </li>)}</ul>}
    </div>
  );
}

export interface Routine { id: string; key: string; name: string; schedule: { kind: string; hour?: number; minute?: number; weekday?: number; minutes?: number }; enabled: boolean; last_run_at: string | null }
interface RunRow { id: string; trigger: string; task: string; status: string; started_at: string; updated_at: string; error: string; company: string | null; result: string }

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const TRIGGER: Record<string, string> = { routine: 'On schedule', manual: 'You asked', chat: 'From chat', routed: 'Supervisor asked', case_created: 'New case',
  expert_done: 'After another expert', form_questions: 'Side panel', interview: 'Interview booked', hand_back: 'You handed back' };
const STATUS: Record<string, [string, 'ok' | 'warn' | 'waiting' | 'quiet']> = { succeeded: ['Done', 'ok'], failed: ['Failed', 'warn'], running: ['Working', 'waiting'],
  queued: ['Queued', 'waiting'], retry_wait: ['Retrying', 'waiting'] };

function every(s: Routine['schedule']) {
  if (s.kind === 'every') return `every ${s.minutes} minutes`;
  return s.kind === 'weekly' ? `every ${DAYS[s.weekday ?? 0]}` : 'every day';
}

export function SchedulesPanel({ expert, routines }: { expert: string; routines: Routine[] }) {
  const qc = useQueryClient();
  const runs = useQuery({ queryKey: ['jd', 'runs', expert], queryFn: () => api.get<{ runs: RunRow[] }>(`/experts/${expert}/runs`).then(r => r.runs), refetchInterval: 5000 });
  const change = useMutation({ mutationFn: ({ id, body }: { id: string; body: { enabled?: boolean; hour?: number } }) => api.patch(`/experts/routines/${id}`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['jd', 'expert', expert] }) });
  return (
    <div className="jd-panel">
      <section><h2>Recurring</h2>
        {routines.length === 0 ? <p className="jd-empty">Nothing on a schedule. This expert works when Supervisor, you or the side panel ask.</p> :
          <ul className="jd-sched">{routines.map(r => <li key={r.id}>
            <div><strong>{r.name}</strong><span className="jd-meta">{every(r.schedule)}{r.last_run_at ? `, last ran ${when(r.last_run_at)}` : ', not run yet'}</span></div>
            {r.schedule.kind !== 'every' && <label className="jd-sched-at">at <select value={r.schedule.hour ?? 0} disabled={change.isPending} aria-label={`${r.name}: hour`}
              onChange={e => change.mutate({ id: r.id, body: { hour: Number(e.target.value) } })}>
              {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, '0')}:00</option>)}</select></label>}
            <label className="jd-check"><input type="checkbox" checked={r.enabled} disabled={change.isPending}
              onChange={e => change.mutate({ id: r.id, body: { enabled: e.target.checked } })} /> {r.enabled ? 'On' : 'Paused'}</label>
          </li>)}</ul>}
        <p className="jd-meta">Times are in your time zone from policy.yaml. Runs missed while the laptop was off catch up when JobDots wakes.</p>
      </section>
      <section><h2>History</h2>
        {runs.isLoading ? <p className="jd-meta">Loading runs…</p> : !runs.data?.length ? <p className="jd-empty">No runs yet.</p> :
          <ul className="jd-sched jd-history">{runs.data.map(r => { const [word, tone] = STATUS[r.status] ?? [r.status, 'quiet']; return <li key={r.id}>
            <div><strong>{TRIGGER[r.trigger] ?? (r.trigger || 'Run')}{r.company && <> · {r.company}</>}</strong>
              <span className="jd-meta">{[r.result || r.task.replace(/_/g, ' '), when(r.started_at)].filter(Boolean).join(' · ')}</span>
              {r.error && <span className="jd-note jd-warn">{r.error}</span>}</div>
            <Chip tone={tone}>{word}</Chip></li>; })}</ul>}
      </section>
    </div>
  );
}

export function ModelSetting({ expert }: { expert: string }) {
  const qc = useQueryClient();
  const s = useQuery({ queryKey: ['jd', 'settings', expert], queryFn: () => api.get<{ uses_model: boolean; model: string; options: string[] }>(`/experts/${expert}/settings`) });
  const save = useMutation({ mutationFn: (model: string) => api.put(`/experts/${expert}/settings`, { model }), onSuccess: () => qc.invalidateQueries({ queryKey: ['jd', 'settings', expert] }) });
  if (!s.data?.uses_model) return null;
  return (
    <section><h2>Model</h2>
      <label className="jd-model">Thinks with <select value={s.data.model} disabled={save.isPending} onChange={e => save.mutate(e.target.value)} aria-label="Model">
        <option value="">Default (best available, falls back when one is busy)</option>
        {s.data.options.map(m => <option key={m} value={m}>{m.split('/').pop()}</option>)}</select></label>
      <p className="jd-meta">{save.isSuccess ? 'Saved. ' : ''}A chosen model goes first; the others stay behind it for when it hits its limit. <Link to="/">Model use is on the Dashboard.</Link></p>
    </section>
  );
}
