// JobDots — one expert: who it is, what it may do, its routines and its recent steps.
import { lazy, Suspense, type ReactElement } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { ExpertAvatar } from '../../components/experts/ExpertAvatar';
import { useRoster } from '../../jobdots/api';
import { Chip, when } from '../../jobdots/cards';
import { CustomEditor } from './CustomExpert';
import { ExpertChat } from './ExpertChat';
import { MemoryPanel, ModelSetting, SchedulesPanel, type Routine } from '../../jobdots/ExpertPanels';
import { BrowserPanel } from '../../jobdots/AgentBrowser';

// Each expert's own work lives on its page: Scout's jobs and cases, Answerer's answer bank, Recon's contacts.
const FoundJobs = lazy(() => import('./FoundJobs'));
const Cases = lazy(() => import('./Cases'));
const AnswerBank = lazy(() => import('./AnswerBank'));
const Contacts = lazy(() => import('./Contacts'));
type Tab = { id: string; label: string; body?: () => ReactElement };
const WORK: Record<string, Tab[]> = {
  scout: [{ id: 'jobs', label: 'Jobs', body: () => <FoundJobs embedded /> }, { id: 'cases', label: 'Cases', body: () => <Cases embedded /> }],
  answerer: [{ id: 'answers', label: 'Answer bank', body: () => <AnswerBank embedded /> }],
  recon: [{ id: 'contacts', label: 'Contacts', body: () => <Contacts embedded /> }],
};

interface Detail {
  spec: { id: string; name: string; role: string; description: string; policy_notes: string; status: string; tools: string[]; action_kinds: string[]; owner: string };
  routines: Routine[];
  steps: { id: number; kind: string; summary: string; case_id: string | null; at: string }[];
}

export default function ExpertPage() {
  const { id = '' } = useParams();
  const detail = useQuery({ queryKey: ['jd', 'expert', id], queryFn: () => api.get<Detail>(`/experts/${id}`), refetchInterval: 5000 });
  const live = (useRoster().data ?? []).find(e => e.id === id);
  const [params, setParams] = useSearchParams();
  const reads = detail.data?.spec.tools.includes('fetch_public_page') || id === 'scout' || id === 'applicant';
  const tabs: Tab[] = [{ id: 'chat', label: 'Chat' }, ...(WORK[id] ?? []),
    ...(reads ? [{ id: 'browser', label: 'Browser', body: () => <BrowserPanel expert={id} name={detail.data!.spec.name} /> }] : []), { id: 'memory', label: 'Memory' }, { id: 'schedules', label: 'Schedules' }, { id: 'about', label: 'About' }];
  const tab = tabs.find(t => t.id === params.get('tab'))?.id ?? 'chat';
  const setTab = (t: string) => setParams(t === 'chat' ? {} : { tab: t }, { replace: true });
  const work = tabs.find(t => t.id === tab)?.body;
  if (detail.isLoading) return <div className="jd-page"><p className="jd-meta">Loading…</p></div>;
  if (!detail.data) return <div className="jd-page"><p className="jd-empty">Unknown expert.</p></div>;
  const { spec, routines, steps } = detail.data;
  return (
    <div className="jd-page jd-expert-page">
      <header className="jd-expert-head">
        <ExpertAvatar expert={spec.id} name={spec.name} state={live?.state} step={live?.step} approvals={live?.approvals} size={56} interactive />
        <div><h1>{spec.name}</h1><p className="jd-lede">{live?.state === 'working' && live.step ? live.step : spec.role}</p>
          {spec.status !== 'active' && spec.owner !== 'user' && <Chip tone="quiet">{spec.status === 'draft' ? 'Not built yet' : 'Paused'}</Chip>}</div>
        <div className="jd-filters jd-tabs" role="tablist" aria-label="View">
          {tabs.map(t => <button key={t.id} role="tab" aria-selected={tab === t.id} className={`jd-btn${tab === t.id ? ' jd-on' : ''}`} onClick={() => setTab(t.id)}>{t.label}</button>)}
        </div>
      </header>
      {tab === 'chat' ? <ExpertChat expert={spec.id} name={spec.name} role={spec.role} />
        : tab === 'memory' ? <MemoryPanel expert={spec.id} name={spec.name} />
        : tab === 'schedules' ? <SchedulesPanel expert={spec.id} routines={routines} />
        : work ? <Suspense fallback={<p className="jd-meta">Opening…</p>}>{work()}</Suspense> : <>
      {spec.owner === 'user' && <CustomEditor id={spec.id} />}
      {spec.description && spec.owner !== 'user' && <p>{spec.description}</p>}
      {spec.policy_notes && <p className="jd-meta">{spec.policy_notes}</p>}
      <ModelSetting expert={spec.id} />
      {routines.length > 0 && <p className="jd-meta">{routines.length} routine{routines.length === 1 ? '' : 's'} on a schedule: see <button className="jd-link" onClick={() => setTab('schedules')}>Schedules</button>.</p>}
      <section><h2>Recent steps</h2>
        {steps.length === 0 ? <p className="jd-empty">Nothing yet.</p> :
          <ol className="jd-timeline">{steps.map(s => <li key={s.id} className="jd-tl-event"><div className="jd-event">
            <span className="jd-dot" data-kind={s.kind} aria-hidden="true" />
            <p>{s.summary}{s.case_id && <> <Link to={`/cases/${s.case_id}`} className="jd-link">case</Link></>}<span className="jd-meta"> {when(s.at)}</span></p>
          </div></li>)}</ol>}
      </section>
      </>}
    </div>
  );
}
