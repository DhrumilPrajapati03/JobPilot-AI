-- A typed card on an expert's chat reply (for example Scout's table of jobs), rendered by the app.
alter table public.expert_message add column card jsonb;
