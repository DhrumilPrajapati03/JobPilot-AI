-- Scout reads careers pages that have no feed (in the agent browser).
alter table public.job_sources drop constraint job_sources_ats_check;
alter table public.job_sources add constraint job_sources_ats_check check (ats = any (array['greenhouse','lever','ashby',
  'smartrecruiters','himalayas','remotive','mcp','careers']));
-- Hand-offs also cover "open the form for me" and "review and submit"; each remembers its tab.
alter table public.browser_handoff drop constraint browser_handoff_need_check;
alter table public.browser_handoff add constraint browser_handoff_need_check check (need in ('captcha','login','form','review'));
alter table public.browser_handoff add column target text not null default '';
alter table public.browser_handoff add column detail jsonb not null default '{}'::jsonb;
