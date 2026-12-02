-- The agent browser: pages an expert couldn't get past alone (a CAPTCHA, a sign-in), waiting for you.
create table public.browser_handoff (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  agent text not null,
  case_id uuid references public.job_case(id) on delete cascade,
  run_id uuid,
  url text not null,
  title text not null default '',
  need text not null check (need in ('captcha', 'login')),
  shot text not null default '',
  status text not null default 'waiting' check (status in ('waiting', 'handed_back', 'dismissed')),
  created_at timestamptz not null default now(),
  resolved_at timestamptz
);
create index browser_handoff_user_status on public.browser_handoff (user_id, status, created_at desc);
create unique index browser_handoff_one_waiting on public.browser_handoff (user_id, agent, url) where status = 'waiting';
