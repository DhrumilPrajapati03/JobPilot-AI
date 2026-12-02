-- A job source's own settings; for an MCP server you added: its name, URL, search tool and query argument.
alter table public.job_sources add column config jsonb not null default '{}'::jsonb;
