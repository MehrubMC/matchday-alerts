# Deploying Matchday Alerts

## Existing installations

1. Run the **Dashboard** block below in the Supabase SQL editor. Squad sync uses the existing settings JSON. It needs no new subscriber columns.
2. Add `ADMIN_FAILURE_WEBHOOK_URL` as a GitHub Actions repository secret. Create a dedicated Discord webhook in a channel only you can read. This lets GitHub report failed jobs even if Supabase is down. Without this secret, failures still appear in Actions.
3. Check that `ADMIN_DISCORD_ID` is the same numeric user ID in both GitHub Actions and Supabase. Confirm that GitHub has `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`.
4. Push the updated files to main and deploy the function from the linked checkout with `npx supabase functions deploy api --no-verify-jwt`. GitHub Pages should publish the docs folder. Wait for the next normal check and open the admin panel.
5. Check **Automatically sync my FPL squad** and import once. Review the players marked Manual. Older lists did not store where each name came from, so names outside the newly imported picks are kept. Remove unwanted extras and save.

## Dashboard

Run this block once on new and existing databases. Each normal GitHub run attempt records aggregate counts. There are no usernames, channel URLs or player lists in this table.

```sql
begin;
create table if not exists public.pipeline_runs (
  run_id text not null,
  attempt integer not null,
  created_at timestamptz not null default now(),
  status text not null check (status in ('ok', 'warning', 'failed')),
  detail text not null default '',
  subscribers integer not null,
  alerts integer not null,
  matches integer not null,
  pending integer not null,
  primary key (run_id, attempt)
);
create index if not exists pipeline_runs_time_idx on public.pipeline_runs (created_at desc);
alter table public.pipeline_runs enable row level security;
revoke all on public.pipeline_runs from anon, authenticated;
grant select, insert, delete on public.pipeline_runs to service_role;
commit;
```

## New installation

Create a Supabase project, run the dashboard block above and run this second block. These commands assume the public schema is available to the Supabase REST API.

```sql
begin;
create table if not exists public.subscribers (
  id uuid primary key default gen_random_uuid(),
  discord_user_id text unique not null,
  discord_username text,
  webhook_url text not null,
  edit_token_hash text not null,
  settings jsonb not null default '{"players":[],"clubs":[],"player_clubs":{},"fpl_team_id":null}',
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists subscribers_token_idx on public.subscribers (edit_token_hash);
create table if not exists public.sent_alerts (
  subscriber_id uuid not null references public.subscribers(id) on delete cascade,
  key text not null,
  sent_at timestamptz not null default now(),
  primary key (subscriber_id, key)
);
create index if not exists sent_alerts_time_idx on public.sent_alerts (sent_at);
alter table public.subscribers enable row level security;
alter table public.sent_alerts enable row level security;
revoke all on public.subscribers, public.sent_alerts from anon, authenticated;
grant select, insert, update, delete on public.subscribers, public.sent_alerts to service_role;
commit;
```

### Connect the services

1. Register a Discord OAuth application. Set the exact Pages URL including its trailing slash as a redirect. The app requests identify and webhook.incoming.
2. Set Supabase Edge Function secrets `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `ADMIN_DISCORD_ID`, `ADMIN_GITHUB_TOKEN` and `ALLOWED_ORIGIN`. Use only the site origin for the last value, without the repository path. Restrict the fine-grained GitHub token to this repository with Actions read/write. Replace it before expiry.
3. Run `npx supabase login`, `npx supabase link --project-ref YOUR_PROJECT_REF` and the deploy command above. The function handles its own hashed edit tokens and verifies the Discord account for admin requests.
4. Set the public function URL and Discord client ID in `docs/config.js`. Keep service keys, webhook URLs and client secrets out of the website. Forks should change the repository references in the function and browser code.
5. Enable GitHub Pages from main, /docs. Set the repository secrets from the upgrade list above. Use a server-side service key for the pipeline. Add `DISCORD_WEBHOOK_URL` for samples and single-user delivery, and optionally `API_FOOTBALL_KEY` for club injuries.

### Verify delivery

- Run the automated tests, then sign in and send a test to a private channel. Import and save a squad. Reload to confirm the checkbox and gameweek persist.
- Open the admin panel and replay a past fixture. Confirm the date in Discord. If no matching lineup is found, expect a notice. Check a second account cannot open the panel.
- Check the next two scheduled runs in Actions. Verify fresh dashboard timestamps, a single copy of each relevant alert and a corresponding sent_alerts row. A quiet day can legitimately have zero alerts.
- Verify failure notifications with an isolated test repository and private webhook. Never break production credentials to simulate an outage.
