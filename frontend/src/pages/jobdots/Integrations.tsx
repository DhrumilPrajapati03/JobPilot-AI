// JobDots — Integrations: what JobDots is connected to, browser notifications, and the MCP job servers Scout searches.
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { Chip, when } from '../../jobdots/cards';
import { pushState, thisEndpoint, turnOff, turnOn, type PushState } from '../../jobdots/push';

type State = 'on' | 'partial' | 'broken' | 'off';
interface Service { key: string; name: string; does: string; status: State; detail: string }
interface Server { id: string; name: string; url: string; tool: string; builtin: boolean; enabled: boolean; last_scanned_at: string | null; error: string; jobs: number }
interface Probe { ok: boolean; server: string; tools: string[]; tool: string; query_arg: string; sample: { title: string; company: string; location: string }[]; detail: string }

const WORD: Record<State, [string, 'ok' | 'warn' | 'quiet']> = { on: ['Connected', 'ok'], partial: ['Needs attention', 'warn'], broken: ['Broken', 'warn'], off: ['Not set up', 'quiet'] };
const KEY = ['jd', 'integrations'];

interface PushInfo { configured: boolean; public_key: string; browsers: { endpoint: string; label: string; since: string; last_ok_at: string | null }[] }

function Notifications() {
  const qc = useQueryClient();
  const info = useQuery({ queryKey: ['jd', 'push'], queryFn: () => api.get<PushInfo>('/integrations/push') });
  const [state, setState] = useState<PushState | null>(null);
  const [mine, setMine] = useState('');
  const check = () => { pushState().then(setState); thisEndpoint().then(setMine); };
  useEffect(check, []);
  const done = () => { check(); qc.invalidateQueries({ queryKey: ['jd', 'push'] }); };
  const on = useMutation({ mutationFn: () => turnOn(info.data!.public_key), onSuccess: done });
  const off = useMutation({ mutationFn: turnOff, onSuccess: done });
  const test = useMutation({ mutationFn: () => api.post<{ sent: number; browsers: number }>('/integrations/push/test') });
  const error = (on.error || off.error || test.error) as Error | null;
  const browsers = info.data?.browsers ?? [];
  return (
    <section><h2>Notifications</h2>
      <p className="jd-meta">A notification when a draft needs your approval, a recruiter replies, an interview invite or rejection arrives, or an expert keeps failing. Works with the tab closed while the browser runs.</p>
      {info.isLoading || state === null ? <p className="jd-meta">Checking this browser…</p> :
        !info.data?.configured ? <p className="jd-note">Not set up yet. In <code>backend</code> run <code>python scripts/make_push_key.py</code>, then <code>docker compose up -d --build api worker</code>.</p> :
        <div className="jd-int-push">
          <p><strong>{state === 'on' ? 'On in this browser.' : state === 'denied' ? 'Blocked in this browser.' : state === 'unsupported' ? "This browser can't show notifications." : 'Off in this browser.'}</strong>
            {state === 'denied' && " Allow notifications for this site in the browser's site settings, then reload."}</p>
          <div className="jd-int-actions">
            {state === 'off' && <button className="jd-btn jd-primary" disabled={on.isPending} onClick={() => on.mutate()}>{on.isPending ? 'Turning on…' : 'Turn on in this browser'}</button>}
            {state === 'on' && <button className="jd-btn" disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? 'Sending…' : 'Send a test'}</button>}
            {state === 'on' && <button className="jd-btn" disabled={off.isPending} onClick={() => off.mutate()}>{off.isPending ? 'Turning off…' : 'Turn off in this browser'}</button>}
          </div>
          {test.data && <p className="jd-note" role="status">Sent to {test.data.sent} of {test.data.browsers} browser{test.data.browsers === 1 ? '' : 's'}.</p>}
          {error && <p className="jd-note jd-warn" role="alert">{error.message}</p>}
          {browsers.length > 0 && <ul className="jd-sched jd-int">{browsers.map(b => <li key={b.endpoint}>
            <div><strong>{b.label || 'A browser'}{b.endpoint === mine && ' (this one)'}</strong>
              <span className="jd-meta">On since {when(b.since)}{b.last_ok_at ? `, last notified ${when(b.last_ok_at)}` : ', nothing sent yet'}</span></div>
          </li>)}</ul>}
        </div>}
    </section>
  );
}

function AddServer({ full }: { full: boolean }) {
  const qc = useQueryClient();
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [tool, setTool] = useState('');
  const body = () => ({ url: url.trim(), name: name.trim(), tool: tool.trim() });
  const test = useMutation({ mutationFn: () => api.post<Probe>('/integrations/mcp/test', body()) });
  const add = useMutation({ mutationFn: () => api.post('/integrations/mcp', body()),
    onSuccess: () => { setUrl(''); setName(''); setTool(''); test.reset(); qc.invalidateQueries({ queryKey: KEY }); } });
  const r = test.data;
  if (full) return <p className="jd-meta">You've added the most servers JobDots keeps. Remove one to add another.</p>;
  return (
    <form className="jd-int-add" onSubmit={e => { e.preventDefault(); if (url.trim()) test.mutate(); }}>
      <h3>Add a server</h3>
      <p className="jd-meta">Any MCP server that searches jobs over HTTPS. Scout calls only its search tool, with your target roles, on every scan.</p>
      <div className="jd-int-fields">
        <label><span>Server address</span><input className="jd-input" type="url" required value={url} onChange={e => { setUrl(e.target.value); test.reset(); }} placeholder="https://example.org/mcp" /></label>
        <label><span>Name <small className="jd-meta">(optional)</small></span><input className="jd-input" value={name} maxLength={60} onChange={e => setName(e.target.value)} placeholder="What you call it" /></label>
        <label><span>Search tool <small className="jd-meta">(optional)</small></span><input className="jd-input" value={tool} maxLength={80} onChange={e => { setTool(e.target.value); test.reset(); }} placeholder="JobDots picks one" /></label>
      </div>
      <div className="jd-int-actions">
        <button className="jd-btn" disabled={!url.trim() || test.isPending}>{test.isPending ? 'Testing…' : 'Test server'}</button>
        {r?.ok && <button type="button" className="jd-btn jd-primary" disabled={add.isPending} onClick={() => add.mutate()}>{add.isPending ? 'Adding…' : 'Add server'}</button>}
      </div>
      {test.error && <p className="jd-note jd-warn" role="alert">{(test.error as Error).message}</p>}
      {add.error && <p className="jd-note jd-warn" role="alert">{(add.error as Error).message}</p>}
      {r && <div className="jd-int-result" role="status">
        <p><strong>{r.ok ? 'Works.' : 'Not usable yet.'}</strong> {r.detail}{r.tool && <> Search tool: <code>{r.tool}</code>, role goes in <code>{r.query_arg}</code>.</>}</p>
        {r.sample.length > 0 && <ul>{r.sample.map((j, i) => <li key={i}>{j.title}<span className="jd-meta">{[j.company, j.location].filter(Boolean).join(', ')}</span></li>)}</ul>}
        {!r.ok && r.tools.length > 0 && <p className="jd-meta">Its tools: {r.tools.join(', ')}. Type the search one above and test again.</p>}
      </div>}
    </form>
  );
}

export default function Integrations() {
  const qc = useQueryClient();
  const data = useQuery({ queryKey: KEY, queryFn: () => api.get<{ services: Service[]; mcp: Server[]; max_custom: number }>('/integrations') });
  const refresh = () => qc.invalidateQueries({ queryKey: KEY });
  const pause = useMutation({ mutationFn: (s: Server) => api.patch(`/discovery/sources/${s.id}`, { enabled: !s.enabled }), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.delete(`/integrations/mcp/${id}`), onSuccess: refresh });
  const servers = data.data?.mcp ?? [];
  const custom = servers.filter(s => !s.builtin).length;
  return (
    <div className="jd-page">
      <header className="jd-page-head"><h1>Integrations</h1>
        <p className="jd-lede">What your experts are connected to, and where they reach you. Keys live in your .env file and never show here; this page only says whether each one works.</p></header>
      <section><h2>Connections</h2>
        {data.isLoading ? <p className="jd-meta">Checking connections…</p> : data.error ? <p className="jd-note jd-warn" role="alert">{(data.error as Error).message}</p> :
          <ul className="jd-sched jd-int">{data.data!.services.map(s => { const [word, tone] = WORD[s.status]; return <li key={s.key}>
            <div><strong>{s.name}</strong><span className="jd-meta">{s.does}</span><span className="jd-int-detail">{s.detail}</span></div>
            <Chip tone={tone}>{word}</Chip></li>; })}</ul>}
      </section>
      <Notifications />
      <section><h2>Job servers (MCP)</h2>
        <p className="jd-meta">Scout searches these by your target roles alongside the job boards it follows.</p>
        {!data.isLoading && servers.length === 0 && <p className="jd-empty">No job servers yet.</p>}
        <ul className="jd-sched jd-int">{servers.map(s => <li key={s.id}>
          <div><strong>{s.name}</strong><span className="jd-meta">{s.builtin ? 'Built in' : 'Added by you'} · {s.url.replace(/^https:\/\//, '')}</span>
            <span className="jd-int-detail">{s.error ? s.error : s.last_scanned_at ? `${s.jobs} jobs at the last scan, ${when(s.last_scanned_at)}` : 'Not scanned yet. Scout reads it on the next scan.'}</span></div>
          <label className="jd-check"><input type="checkbox" checked={s.enabled} disabled={pause.isPending} onChange={() => pause.mutate(s)} /> {s.enabled ? 'On' : 'Paused'}</label>
          {!s.builtin && <button className="jd-link" disabled={remove.isPending} onClick={() => remove.mutate(s.id)}>Remove</button>}
        </li>)}</ul>
        {data.data && <AddServer full={custom >= data.data.max_custom} />}
      </section>
    </div>
  );
}
