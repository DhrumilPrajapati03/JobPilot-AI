-- Chat with each expert (Day 17): your messages, the expert's replies, and the run a reply started.
create table public.expert_message (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  agent text not null,
  role text not null check (role in ('user','expert')),
  text text not null default '',
  case_id uuid references public.job_case(id) on delete set null,
  run_id uuid references public.agent_runs(id) on delete set null,   -- the work this reply started; its steps show live
  created_at timestamptz not null default now()
);
create index expert_message_thread_idx on public.expert_message (user_id, agent, id);
