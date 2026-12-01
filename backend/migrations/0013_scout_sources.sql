-- Scout sources (Day 18): MCP job servers, and boards Scout found by web search.
alter table public.job_sources drop constraint job_sources_ats_check;
alter table public.job_sources add constraint job_sources_ats_check check (ats = any (array['greenhouse','lever','ashby',
  'smartrecruiters','himalayas','remotive','mcp']));
-- Who added it: you, Scout's web search, or a built-in MCP source.
alter table public.job_sources add column origin text not null default 'you' check (origin in ('you','search','mcp'));
-- Everyone who already follows boards also gets Jobicy (a public job-search MCP server); they can switch it off.
insert into public.job_sources (user_id, ats, slug, company, enabled, origin)
select distinct user_id, 'mcp', 'jobicy', 'Jobicy', true, 'mcp' from public.job_sources
on conflict (user_id, ats, slug) do nothing;
