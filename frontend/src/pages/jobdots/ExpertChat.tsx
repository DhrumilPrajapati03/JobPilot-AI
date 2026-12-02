// JobDots — chat with one expert. The thread mixes your messages, the expert's replies, and
// live run cards: the avatar is the status (working, done, failed, waiting), and each step
// ticks in as it happens. No spinners: the expert's face and the words carry the state.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, Check, CircleAlert, Clock, ThumbsDown, ThumbsUp } from 'lucide-react';
import api from '../../lib/api';
import { ExpertAvatar } from '../../components/experts/ExpertAvatar';
import { useCases } from '../../jobdots/api';
import { when } from '../../jobdots/cards';
import { JobsCard, type FoundJobs } from '../../jobdots/JobTable';

interface Step { kind: string; summary: string; at: string }
interface Run { id: string; status: string; error: string; updated_at: string; steps: Step[] }
interface Message { id: number; role: 'user' | 'expert'; text: string; case_id: string | null; run_id: string | null; at: string; company: string | null; card?: ({ kind: 'jobs' } & FoundJobs) | { kind: 'memory'; text: string } | null; reaction?: 'up' | 'down' | null }
interface Thread { messages: Message[]; runs: Record<string, Run>; activity: { run_id: string; at: string; case_id: string | null; company: string | null }[] }

const SUGGEST: Record<string, string[]> = {
  supervisor: ['What needs me today?', 'Where is each case stuck?', 'Here is a job description: …'],
  scout: ['Show me every job you found', 'Scan the boards now', 'Why are most scores low?'],
  researcher: ['Research this company again', 'What do we know about them?'],
  comp_analyst: ['What does this role pay?', 'What should I ask for?'],
  recon: ['Find the people at this company', 'Who is the best person to email?'],
  tailor: ['Tailor my resume for this case', 'What did you change last time?'],
  email_outreach: ['Draft the outreach email', 'Why this subject line?'],
  connector: ['Propose LinkedIn invitations', 'Who did you pick and why?'],
  dm_outreach: ['Message the people who accepted', 'Ask my connections for a referral'],
  inbox: ['Check Gmail now', 'Any replies this week?'],
  interview_buddy: ['Prepare me for the interview', 'What will they ask in the technical round?'],
};

const RUN_WORDS: Record<string, [string, string]> = {
  queued: ['Queued', 'acknowledged'], retry_wait: ['Retrying soon', 'acknowledged'], running: ['Working', 'working'],
  succeeded: ['Done', 'done'], failed: ['Failed', 'failed'],
};

function RunCard({ run, expert, name, label }: { run: Run; expert: string; name: string; label?: string }) {
  const [words, state] = RUN_WORDS[run.status] ?? [run.status, 'idle'];
  const [open, setOpen] = useState(run.status !== 'succeeded');
  const live = run.status === 'running' || run.status === 'queued' || run.status === 'retry_wait';
  const shown = open ? run.steps : run.steps.slice(-1);
  return (
    <div className="jd-run" data-status={run.status}>
      <div className="jd-run-head">
        <ExpertAvatar expert={expert} name={name} state={state} step={run.steps.at(-1)?.summary} size={28} />
        <div className="jd-run-title"><strong>{label ?? (run.status === 'succeeded' ? `${name} finished` : run.status === 'failed' ? `${name} hit a problem` : `${name} is on it`)}</strong>
          <span className={`jd-run-state jd-run-${state}`}>{run.status === 'succeeded' ? <Check size={12} /> : run.status === 'failed' ? <CircleAlert size={12} /> : <Clock size={12} />}{words}</span></div>
        {run.steps.length > 1 && <button className="jd-link" onClick={() => setOpen(!open)}>{open ? 'Less' : `${run.steps.length} steps`}</button>}
      </div>
      {shown.length > 0 && <ol className="jd-run-steps" aria-live={live ? 'polite' : undefined}>
        {shown.map((s, i) => <li key={i} data-kind={s.kind}><span className="jd-step-dot" aria-hidden="true" />{s.summary}<span className="jd-meta"> {when(s.at)}</span></li>)}
      </ol>}
      {live && run.steps.length === 0 && <p className="jd-meta jd-run-wait">{run.status === 'running' ? 'Starting…' : 'Waiting for the worker to pick it up.'}</p>}
      {run.status === 'failed' && run.error && <p className="jd-note jd-warn">{run.error}</p>}
    </div>
  );
}

function Reactions({ expert, id, value }: { expert: string; id: number; value: 'up' | 'down' | null }) {
  const qc = useQueryClient();
  const set = useMutation({ mutationFn: (r: 'up' | 'down' | null) => api.put(`/experts/${expert}/chat/${id}/reaction`, { reaction: r }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['jd', 'chat', expert] }) });
  const btn = (r: 'up' | 'down', Icon: typeof ThumbsUp, label: string) =>
    <button className="jd-react" aria-pressed={value === r} aria-label={label} title={label} disabled={set.isPending}
      onClick={() => set.mutate(value === r ? null : r)}><Icon size={13} /></button>;
  return <span className="jd-reacts">{btn('up', ThumbsUp, 'Helpful')}{btn('down', ThumbsDown, 'Not helpful')}</span>;
}

export function ExpertChat({ expert, name, role }: { expert: string; name: string; role: string }) {
  const qc = useQueryClient();
  const cases = useCases();
  const [text, setText] = useState('');
  const [caseId, setCaseId] = useState('');
  const [pending, setPending] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const thread = useQuery({
    queryKey: ['jd', 'chat', expert], queryFn: () => api.get<Thread>(`/experts/${expert}/chat`),
    refetchInterval: q => Object.values(q.state.data?.runs ?? {}).some(r => ['queued', 'running', 'retry_wait'].includes(r.status)) ? 1500 : 6000,
  });
  const send = useMutation({
    mutationFn: (t: string) => api.post(`/experts/${expert}/chat`, { text: t, case_id: caseId || null }),
    onMutate: t => setPending(t),
    onSettled: () => { setPending(null); qc.invalidateQueries({ queryKey: ['jd'] }); },
  });
  const items = useMemo(() => {
    const d = thread.data;
    if (!d) return [];
    const list: { at: string; kind: 'msg' | 'activity'; msg?: Message; run?: Run; company?: string | null }[] =
      d.messages.map(m => ({ at: String(m.at), kind: 'msg' as const, msg: m, run: m.run_id ? d.runs[m.run_id] : undefined }));
    for (const a of d.activity) if (d.runs[a.run_id]) list.push({ at: String(a.at), kind: 'activity', run: d.runs[a.run_id], company: a.company });
    return list.sort((x, y) => x.at.localeCompare(y.at));
  }, [thread.data]);
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }); }, [items.length, pending]);
  const open = (cases.data ?? []).filter(c => !c.legacy && c.status === 'open');
  const submit = () => { const t = text.trim(); if (t && !send.isPending) { setText(''); send.mutate(t); } };

  return (
    <section className="jd-chat" aria-label={`Chat with ${name}`}>
      <div className="jd-chat-log" role="log" aria-live="polite">
        {items.length === 0 && !pending && <div className="jd-chat-empty">
          <ExpertAvatar expert={expert} name={name} size={56} />
          <p><strong>{name}</strong></p>{role && <p className="jd-meta">{role}</p>}
          <p className="jd-meta">Ask what it's doing, or tell it what to do. Its work shows up here as it happens.</p>
        </div>}
        {items.map((it, i) => it.kind === 'activity' && it.run
          ? <RunCard key={`a${i}`} run={it.run} expert={expert} name={name} label={`${name} worked${it.company ? ` on ${it.company}` : ''}`} />
          : it.msg && <div key={it.msg.id} className={`jd-msg jd-msg-${it.msg.role}`}>
              {it.msg.role === 'expert' && <ExpertAvatar expert={expert} name={name} size={28} />}
              <div className="jd-msg-body">
                <p className="jd-bubble">{it.msg.text}</p>
                {it.msg.card?.kind === 'jobs' && <JobsCard data={it.msg.card} />}
                {it.msg.card?.kind === 'memory' && <p className="jd-mem-saved">Saved to memory: {it.msg.card.text} <Link to={`/experts/${expert}?tab=memory`}>See memory</Link></p>}
                {it.msg.role === 'expert' && <Reactions expert={expert} id={it.msg.id} value={it.msg.reaction ?? null} />}
                {it.msg.case_id && <Link className="jd-meta" to={`/cases/${it.msg.case_id}`}>{it.msg.company ?? 'Open the case'}</Link>}
                {it.run && <RunCard run={it.run} expert={expert} name={name} />}
              </div>
            </div>)}
        {pending && <>
          <div className="jd-msg jd-msg-user"><div className="jd-msg-body"><p className="jd-bubble">{pending}</p></div></div>
          <div className="jd-msg jd-msg-expert"><ExpertAvatar expert={expert} name={name} state="working" step="Thinking" size={28} />
            <div className="jd-msg-body"><p className="jd-bubble jd-thinking">{name} is thinking…</p></div></div>
        </>}
        {send.error && <p className="jd-note jd-warn" role="alert">{(send.error as Error).message}</p>}
        <div ref={end} />
      </div>
      <div className="jd-chat-suggest">{(SUGGEST[expert] ?? ['What are you working on?']).map(s =>
        <button key={s} className="jd-chip-btn" onClick={() => setText(s.replace(': …', ':\n'))}>{s}</button>)}</div>
      <div className="jd-composer">
        <select value={caseId} onChange={e => setCaseId(e.target.value)} aria-label="About which case" className="jd-case-pick">
          <option value="">Any case</option>{open.map(c => <option key={c.id} value={c.id}>{c.company}</option>)}</select>
        <textarea value={text} rows={1} placeholder={`Message ${name}`} aria-label={`Message ${name}`}
          onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); } }} />
        <button className="jd-send" aria-label="Send" disabled={!text.trim() || send.isPending} onClick={submit}><ArrowUp size={16} /></button>
      </div>
    </section>
  );
}
