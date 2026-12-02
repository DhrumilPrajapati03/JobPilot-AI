// JobDots — every job Scout scored, strong or weak, with the reason beside each score.
// The score carries a word (Strong, Below your bar, Held back) so colour is never the only signal.
import { Link } from 'react-router-dom';
import { ExternalLink } from 'lucide-react';
import { when } from './cards';

export interface FoundJob {
  id: string; company: string; title: string; location: string; remote: boolean | null; url: string;
  score: number; match: number | null; blocked: string[]; verdict: 'strong' | 'below' | 'blocked';
  matched: string[]; missing: string[]; found_at: string | null; closed: boolean; source: string; case_id: string | null;
}
export interface FoundJobs {
  threshold: number; days: number; total: number; counts: Record<'strong' | 'below' | 'blocked', number>; jobs: FoundJob[];
}

export const VERDICT: Record<FoundJob['verdict'], string> = { strong: 'Strong', below: 'Below your bar', blocked: 'Held back' };

function why(j: FoundJob, bar: number) {
  if (j.verdict === 'blocked') return j.blocked[0] + (j.blocked.length > 1 ? ` (+${j.blocked.length - 1} more)` : '');
  if (j.verdict === 'strong') return j.case_id ? 'Case opened' : 'Clears your bar of ' + bar;
  const gap = j.missing.length ? `missing ${j.missing.slice(0, 3).join(', ')}` : 'few of your skills named';
  return `${bar - j.score} under your bar of ${bar}; ${gap}`;
}

export function JobRows({ jobs, threshold }: { jobs: FoundJob[]; threshold: number }) {
  return (
    <ol className="jd-jobs" aria-label="Jobs Scout scored">
      {jobs.map(j => (
        <li key={j.id} className="jd-job" data-verdict={j.verdict}>
          <div className="jd-job-score" title={j.match != null && j.verdict === 'blocked' ? `Fit before rules: ${j.match}` : undefined}>
            <strong>{j.score}</strong>
            <span>{VERDICT[j.verdict]}</span>
          </div>
          <div className="jd-job-main">
            <p className="jd-job-title">
              {j.url ? <a href={j.url} target="_blank" rel="noreferrer">{j.title}<ExternalLink size={12} aria-label="(opens the posting)" /></a> : j.title}
            </p>
            <p className="jd-meta">{[j.company, j.location || (j.remote ? 'Remote' : 'Location not given'), j.source].filter(Boolean).join(' · ')}
              {j.found_at && <> · found {when(j.found_at)}</>}{j.closed && ' · closed'}</p>
            <p className="jd-job-why">{why(j, threshold)}
              {j.verdict === 'blocked' && j.match != null && <span className="jd-meta"> · fit before rules {j.match}</span>}
              {j.case_id && <> · <Link to={`/cases/${j.case_id}`}>Open the case</Link></>}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

/** Scout's chat reply card: the counts, the best rows, and the way to all of them. */
export function JobsCard({ data }: { data: FoundJobs }) {
  return (
    <div className="jd-jobs-card">
      <p className="jd-jobs-sum">
        <strong>{data.total}</strong> jobs scored in the last {data.days} days: {data.counts.strong} strong,{' '}
        {data.counts.below} below your bar of {data.threshold}, {data.counts.blocked} held back by your rules.
      </p>
      <JobRows jobs={data.jobs} threshold={data.threshold} />
      {data.total > data.jobs.length && <Link className="jd-link" to="/experts/scout?tab=jobs">See all {data.total} jobs</Link>}
    </div>
  );
}
