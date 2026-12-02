// JobDots — the experts' browser: what it shows, live view, and hand-offs (take over, hand back).
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../lib/api';
import { Chip, when } from './cards';

export interface Handoff { id: string; agent: string; case_id: string | null; url: string; title: string; need: Need; shot: string; created_at: string; company: string | null; detail?: ReviewDetail }
type Need = 'captcha' | 'login' | 'form' | 'review';
interface ReviewDetail { counts?: Record<string, number>; check?: string[]; attached_resume?: boolean }
interface Recent { agent: string; summary: string; at: string; shot: string; url: string | null; run_id: string }
interface BrowserInfo { configured: boolean; reachable: boolean; pages: { title: string; url: string }[]; view_url?: string; password?: string; recent: Recent[]; handoffs: Handoff[] }

const NEED: Record<Need, string> = { captcha: 'a check that you’re human', login: 'a sign-in', form: 'a page without the application form', review: 'a filled form' };
const host = (u: string | null) => { try { return u ? new URL(u).hostname.replace(/^www\./, '') : ''; } catch { return u ?? ''; } };
const nameOf = (agent: string) => agent.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());

export function useBrowser(agent?: string) {
  return useQuery({ queryKey: ['jd', 'browser', agent ?? ''], refetchInterval: 4000,
    queryFn: () => api.get<BrowserInfo>(`/browser${agent ? `?agent=${encodeURIComponent(agent)}` : ''}`) });
}

function Shot({ name, alt }: { name: string; alt: string }) {
  const [src, setSrc] = useState('');
  const [gone, setGone] = useState(false);
  useEffect(() => {
    let url = '';
    api.getBlob(`/browser/shot/${name}`).then(b => { url = URL.createObjectURL(b); setSrc(url); }).catch(() => setGone(true));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [name]);
  if (gone) return <div className="jd-shot jd-shot-gone">Screenshot no longer kept</div>;
  return src ? <img className="jd-shot" src={src} alt={alt} /> : <div className="jd-shot jd-shot-wait">Loading screenshot…</div>;
}

export function LiveView({ info, control }: { info: BrowserInfo; control: boolean }) {
  const q = new URLSearchParams({ autoconnect: '1', resize: 'scale', reconnect: '1', view_only: control ? '0' : '1', password: info.password ?? '' });
  return <iframe className="jd-live" title={control ? 'Agent browser, you are in control' : 'Agent browser, watching'} src={`${info.view_url}?${q}`} />;
}

export function HandoffCard({ h, info, onTakeOver, active }: { h: Handoff; info?: BrowserInfo; onTakeOver?: () => void; active?: boolean }) {
  const qc = useQueryClient();
  const done = () => { qc.invalidateQueries({ queryKey: ['jd', 'browser'] }); qc.invalidateQueries({ queryKey: ['jd', 'case'] }); };
  const back = useMutation({ mutationFn: () => api.post(`/browser/handoffs/${h.id}/back`), onSuccess: done });
  const sent = useMutation({ mutationFn: () => api.post(`/browser/handoffs/${h.id}/submitted`), onSuccess: done });
  const dismiss = useMutation({ mutationFn: () => api.post(`/browser/handoffs/${h.id}/dismiss`), onSuccess: done });
  const name = nameOf(h.agent);
  const review = h.need === 'review';
  const takeOver = info?.reachable && onTakeOver
    && <button className={`jd-btn${review && active ? '' : ' jd-primary'}`} onClick={onTakeOver} aria-pressed={active}>{active ? 'You’re in control' : review ? 'Open the form' : 'Take over'}</button>;
  const error = (back.error || dismiss.error || sent.error) as Error | null;
  return (
    <article className="jd-handoff" aria-label={review ? `${name} filled a form for you to check` : `${name} needs you`}>
      <div className="jd-handoff-text">
        <Chip tone="warn">{review ? 'Ready for you' : 'Needs you'}</Chip>
        {review ? <ReviewText h={h} name={name} /> : <>
          <h3>{name} hit {NEED[h.need]} on {host(h.url)}</h3>
          <p className="jd-meta">{h.company ? `${h.company}, ` : ''}{when(h.created_at)}. The page is open in the agent browser. {h.need === 'form'
            ? `Take over, open the application form (click Apply), then hand back: ${name} fills it.`
            : `Take over, get past it, then hand back: ${name} runs again and reads it.`}</p>
        </>}
        <div className="jd-int-actions">
          {review ? <>
            {takeOver}
            <button className={`jd-btn${active ? ' jd-primary' : ''}`} disabled={sent.isPending} onClick={() => sent.mutate()}>{sent.isPending ? 'Saving…' : 'I submitted it'}</button>
            <button className="jd-link" disabled={dismiss.isPending} onClick={() => dismiss.mutate()}>I won’t apply</button>
          </> : <>
            {takeOver}
            <button className={`jd-btn${active ? ' jd-primary' : ''}`} disabled={back.isPending} onClick={() => back.mutate()}>{back.isPending ? 'Handing back…' : `Hand back to ${name}`}</button>
            <button className="jd-link" disabled={dismiss.isPending} onClick={() => dismiss.mutate()}>Skip this page</button>
          </>}
        </div>
        {!info?.reachable && <p className="jd-note jd-warn">The agent browser isn’t running, so there’s nothing to open. Start it, or {review ? 'fill the form from the side panel' : 'skip this page'}.</p>}
        {error && <p className="jd-note jd-warn" role="alert">{error.message}</p>}
      </div>
      {h.shot && <Shot name={h.shot} alt={`What ${name} saw on ${host(h.url)}`} />}
    </article>
  );
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Applicant's filled form: what went in, what to check, and that submitting is yours. */
function ReviewText({ h, name }: { h: Handoff; name: string }) {
  const c = h.detail?.counts ?? {};
  const filled = (c.filled ?? 0) + (c.review ?? 0);
  const check = h.detail?.check ?? [];
  const parts = [plural(filled, 'answer'), c.preserved ? `${c.preserved} already filled` : '', c.missing ? `${c.missing} still empty` : '',
    c.invalid ? `${c.invalid} rejected by the form` : ''].filter(Boolean);
  return <>
    <h3>{name} filled the form{h.company ? ` for ${h.company}` : ''} on {host(h.url)}</h3>
    <p className="jd-meta">{parts.join(', ')}{h.detail?.attached_resume ? '; your tailored resume is attached' : ''}. {when(h.created_at)}.</p>
    {check.length > 0 && <div className="jd-tocheck"><p>Check these before you submit:</p><ul>{check.map((l, i) => <li key={i}>{l || 'A question without a label'}</li>)}</ul></div>}
    <p className="jd-meta">{name} stopped before Submit. Open the form, read it through, and submit it yourself. Then tell JobDots, and the case moves to Applied.</p>
  </>;
}

function stateWords(info: BrowserInfo | undefined): [string, 'ok' | 'warn' | 'waiting' | 'quiet'] {
  if (!info) return ['Checking', 'quiet'];
  if (!info.configured || !info.password) return ['Not set up', 'quiet'];
  if (!info.reachable) return ['Not running', 'warn'];
  const waiting = new Set(info.handoffs.map(h => h.url));
  if (info.pages.some(p => waiting.has(p.url))) return ['Waiting for you', 'warn'];
  return info.pages.length ? ['Reading a page', 'waiting'] : ['Idle', 'ok'];
}

const LEDE: Record<string, string> = { scout: 'Scout reads careers sites that have no job feed', applicant: 'Applicant fills application forms, stopping before Submit,' };

/** An expert's Browser tab: the screen (live or the latest screenshot), its recent pages, hand-offs. */
export function BrowserPanel({ expert, name }: { expert: string; name: string }) {
  const info = useBrowser(expert);
  const [mode, setMode] = useState<'shot' | 'watch' | 'control'>('shot');
  const [picked, setPicked] = useState<string | null>(null);
  const d = info.data;
  const [word, tone] = stateWords(d);
  const recent = d?.recent ?? [];
  const shown = recent.find(r => r.shot === picked) ?? recent[0];
  const live = d?.reachable && d.password && mode !== 'shot';
  const open = d?.pages[0];
  return (
    <div className="jd-panel jd-browser">
      <p className="jd-lede">{LEDE[expert] ?? `${name} reads web pages`} in a real browser on your laptop. Watch it live, or take over when a page needs a person.</p>
      {(d?.handoffs ?? []).map(h => <HandoffCard key={h.id} h={h} info={d} active={mode === 'control'} onTakeOver={() => setMode('control')} />)}
      <div className="jd-screen">
        <div className="jd-screen-bar">
          <Chip tone={tone}>{word}</Chip>
          <span className="jd-screen-url" title={live ? open?.url : shown?.url ?? ''}>{live ? (open ? host(open.url) : 'Blank page') : shown ? host(shown.url) : 'Nothing read yet'}</span>
          {d?.reachable && d.password && <div className="jd-seg" role="group" aria-label="Screen">
            <button className={mode === 'shot' ? 'jd-on' : ''} aria-pressed={mode === 'shot'} onClick={() => setMode('shot')}>Screenshots</button>
            <button className={mode === 'watch' ? 'jd-on' : ''} aria-pressed={mode === 'watch'} onClick={() => setMode('watch')}>Watch live</button>
            <button className={mode === 'control' ? 'jd-on' : ''} aria-pressed={mode === 'control'} onClick={() => setMode('control')}>Take over</button>
          </div>}
        </div>
        {live ? <LiveView info={d!} control={mode === 'control'} />
          : shown ? <Shot name={shown.shot} alt={`${name} on ${host(shown.url)}`} />
          : <div className="jd-shot jd-shot-wait">{d && !d.configured ? 'The agent browser isn’t set up. See Integrations.' : `When ${name} reads a page, it shows here.`}</div>}
        {mode === 'control' && live && <p className="jd-note">You’re in control. {name} may open its own tabs while you work; yours stays open. Hand back when you’re done.</p>}
      </div>
      {recent.length > 0 && <section><h2>Pages read</h2>
        <ul className="jd-film">{recent.map(r => <li key={r.shot}>
          <button className={shown?.shot === r.shot && mode === 'shot' ? 'jd-on' : ''} onClick={() => { setPicked(r.shot); setMode('shot'); }}>
            <strong>{host(r.url) || 'Page'}</strong><span className="jd-meta">{when(r.at)}</span></button></li>)}</ul>
      </section>}
      {d && !d.reachable && d.configured && <p className="jd-meta">Start it with <code>docker compose --profile browser up -d</code>. Meanwhile {name} reads pages without it (no screenshots, no hand-offs).</p>}
    </div>
  );
}

/** Dashboard: every hand-off waiting for you, with the live view when you take one over. */
export function Handoffs() {
  const info = useBrowser();
  const [active, setActive] = useState<string | null>(null);
  const list = info.data?.handoffs ?? [];
  if (!list.length) return null;
  return (
    <section aria-labelledby="handoffs"><h2 id="handoffs">Your experts need a hand ({list.length})</h2>
      {list.map(h => <div key={h.id} className="jd-handoff-wrap">
        <HandoffCard h={h} info={info.data} active={active === h.id} onTakeOver={() => setActive(active === h.id ? null : h.id)} />
        {active === h.id && info.data?.reachable && info.data.password && <LiveView info={info.data} control />}
      </div>)}
    </section>
  );
}
