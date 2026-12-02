-- Expert memory, per-expert settings and reactions (agent-first workspace).
-- What an expert remembers about you; agent '' means every expert remembers it.
create table public.expert_memory (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  agent text not null default '',
  text text not null check (length(text) between 1 and 500),
  source text not null default 'you' check (source in ('you','chat')),
  created_at timestamptz not null default now()
);
create index expert_memory_owner_idx on public.expert_memory (user_id, agent);
create index expert_memory_search_idx on public.expert_memory using gin (to_tsvector('simple', text));

-- Your choices per expert, for now the model it thinks with ('' = the default chain).
create table public.expert_setting (
  user_id uuid not null references auth.users(id) on delete cascade,
  agent text not null,
  model text not null default '',
  updated_at timestamptz not null default now(),
  primary key (user_id, agent)
);

-- Your reaction to an expert's reply.
alter table public.expert_message add column reaction text check (reaction in ('up','down'));
