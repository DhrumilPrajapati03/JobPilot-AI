// JobDots — everything Scout found: strong matches, the ones under your bar, and the ones your
// rules held back, each with its reason. Nothing is hidden for scoring low.
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { JobRows, VERDICT, type FoundJob, type FoundJobs } from '../../jobdots/JobTable';

type Tab = 'all' | FoundJob['verdict'];

export default function FoundJobsPage({ embedded = false }: { embedded?: boolean }) {
  const [tab, setTab] = useState<Tab>('all');
  const [q, setQ] = useState('');
  const [days, setDays] = useState(14);
  const data = useQuery({ queryKey: ['jd', 'scout-jobs', days], queryFn: () => api.get<FoundJobs>(`/experts/scout/jobs?days=${days}`) });
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (data.data?.jobs ?? []).filter(j => (tab === 'all' || j.verdict === tab) &&
      (!needle || `${j.title} ${j.company} ${j.location}`.toLowerCase().includes(needle)));
  }, [data.data, tab, q]);
  const d = data.data;
  const tabs: [Tab, string, number | undefined][] = [['all', 'All', d?.total], ['strong', VERDICT.strong, d?.counts.strong],
    ['below', VERDICT.below, d?.counts.below], ['blocked', VERDICT.blocked, d?.counts.blocked]];

  return (
    <div className={embedded ? 'jd-panel' : 'jd-page'}>
      <header className="jd-page-head">
        {!embedded && <h1>Jobs Scout found</h1>}
        <p className="jd-meta">Every job scored in the last {days} days. Scout opens a case only for strong ones (at least {d?.threshold ?? 80}, no rule against them);
          the rest are here so you can judge for yourself.</p>
        <div className="jd-filters">
          <div className="jd-seg" role="tablist" aria-label="Which jobs">
            {tabs.map(([id, label, n]) => <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>
              {label}{n != null && <span className="jd-count"> {n}</span>}</button>)}
          </div>
          <input className="jd-input" placeholder="Search title, company or place" aria-label="Search jobs" value={q} onChange={e => setQ(e.target.value)} />
          <select className="jd-input jd-days" value={days} onChange={e => setDays(Number(e.target.value))} aria-label="How far back">
            <option value={7}>Last 7 days</option><option value={14}>Last 14 days</option><option value={30}>Last 30 days</option>
          </select>
        </div>
      </header>
      {data.isLoading ? <p className="jd-meta">Loading the jobs…</p>
        : data.error ? <p className="jd-note jd-warn" role="alert">Couldn't load the jobs: {(data.error as Error).message}</p>
        : !shown.length ? <p className="jd-empty">{d?.total ? 'No jobs match this filter.' : 'Nothing scored yet. Ask Scout to scan the boards.'}</p>
        : <JobRows jobs={shown} threshold={d!.threshold} />}
    </div>
  );
}
