# Setting up the Matchday Alerts website (multi-user)

This turns the project into a website where anyone can sign in with Discord,
import their FPL squad, and get their own alerts. There are four pieces, and you
set each one up once:

| Piece | What it does | Where it lives |
|:-|:-|:-|
| The website (`docs/`) | The sign-up and settings page | GitHub Pages (free) |
| The function (`supabase/functions/api`) | Finishes the Discord sign-in, imports FPL squads, saves settings | Supabase (free) |
| The database (`supabase/schema.sql`) | Stores each person's webhook and watchlist | Supabase (free) |
| The pipeline (`main.py`) | Checks matches every 15 minutes and sends each person's alerts | GitHub Actions (free) |

Set aside about 45 minutes. You need a Discord account, a GitHub account (you
have these) and a free Supabase account.

**Your webhook secrets:** never paste a Discord client secret, a Supabase
service key or an edit token into a chat, a screenshot or a file you push.

---

## Part A: Create the Discord application

1. Go to https://discord.com/developers/applications and click **New Application**.
   Name it `Matchday Alerts` (this is the name people see on the alerts).
2. On **General Information**, you can add an icon. It shows up next to the alerts.
3. Open **OAuth2** in the left menu.
   - Copy the **Client ID** (you'll need it in Part D).
   - Click **Reset Secret** and copy the **Client Secret**. It's only shown once.
4. Under **Redirects**, click **Add Redirect** and enter the address of your
   website exactly as it will be, including the trailing slash:
   `https://mehrubmc.github.io/matchday-alerts/`
   (You'll enable the site in Part D. Optionally also add `http://localhost:8000/`
   if you want to test on your own computer.) Click **Save Changes**.

You don't need a bot. The website only asks Discord for two permissions:
`identify` (who you are) and `webhook.incoming` (create a webhook in the channel
you pick).

## Part B: Create the database

1. Go to https://supabase.com, sign in, and click **New project**. Pick any name
   and region and set a database password (you won't need it again).
2. When the project is ready, open **SQL Editor** > **New query**, paste in the
   whole of `supabase/schema.sql`, and click **Run**. It should say "Success".
3. Open **Project Settings** > **API** (or **API Keys**) and copy:
   - the **Project URL** (like `https://abcd1234.supabase.co`),
   - the **service_role** key, or the **secret** key on newer projects. This key
     can read everyone's webhooks, so treat it like a password.

The tables have row level security switched on with no public access, so nobody
can read them with the public key. Only the function and the pipeline can.

## Part C: Deploy the function

Run these from the project folder in PowerShell. `npx` comes with Node.js
(install it from https://nodejs.org if you don't have it).

```powershell
npx supabase login
npx supabase link --project-ref YOUR_PROJECT_REF
npx supabase secrets set DISCORD_CLIENT_ID=YOUR_CLIENT_ID DISCORD_CLIENT_SECRET=YOUR_CLIENT_SECRET ALLOWED_ORIGIN=https://mehrubmc.github.io
npx supabase functions deploy api --no-verify-jwt
```

- `YOUR_PROJECT_REF` is the part of the Project URL before `.supabase.co`.
- `ALLOWED_ORIGIN` is only the site's origin: no path and no trailing slash.
  It stops other websites from calling your function from a browser.
- The deploy might warn that Docker isn't running. You can ignore that.

The function's address is
`https://YOUR_PROJECT_REF.supabase.co/functions/v1/api`. To check that it's alive:

```powershell
curl.exe -X POST https://YOUR_PROJECT_REF.supabase.co/functions/v1/api -H "Content-Type: application/json" -d "{\"action\":\"get\"}"
```

You should get `{"error":"Please sign in again."}`. That's the right answer,
because you didn't send a token. If you get "The server isn't set up yet", one
of the secrets is missing.

## Part D: Publish the website

1. Open `docs/config.js` and fill in:
   - `API_URL`: the function address above,
   - `DISCORD_CLIENT_ID`: the Client ID from Part A.
   Leave `REDIRECT_URI` empty.
2. Commit and push (`git add .`, `git commit -m "Add the website"`, `git push`).
3. On GitHub, open the repo's **Settings** > **Pages**. Under **Build and
   deployment**, set **Source** to **Deploy from a branch**, choose branch
   **main** and folder **/docs**, and click **Save**.
4. After a minute the site is live at `https://mehrubmc.github.io/matchday-alerts/`
   (if your repo has a different name, use that). Make sure this exact address is
   in Discord's **Redirects** (Part A, step 4).
5. Open `https://mehrubmc.github.io/matchday-alerts/?demo=1` to see the signed-in
   page with sample data. It works without any setup, so it's a handy backup for
   a presentation.

## Part E: Connect the pipeline

1. In your GitHub repo, go to **Settings** > **Secrets and variables** >
   **Actions** and add two secrets:
   - `SUPABASE_URL`: the Project URL,
   - `SUPABASE_SERVICE_KEY`: the service_role / secret key.
2. That's all. The workflow already passes them to the script.

**Important:** once those two secrets exist, the pipeline runs for everyone who
signed up on the website and stops using `watchlist.json` and
`DISCORD_WEBHOOK_URL` for alerts. (The `leagues` and news pages in
`watchlist.json` are still shared by everyone.) To keep getting your own alerts,
sign up on the website yourself. To go back to single-person mode, delete the two
secrets.

To check on your own computer (PowerShell):

```powershell
$env:SUPABASE_URL = "https://YOUR_PROJECT_REF.supabase.co"
$env:SUPABASE_SERVICE_KEY = "your key"
python main.py --subscribers
python main.py --force
```

`--subscribers` shows how many people are signed up (never their webhooks).
`--force` with subscribers is a **dry run**: it prints what each person would get
and sends nothing, so you can't spam anyone by accident.

## Part F: Try it end to end

1. Open the website, click **Add to Discord**, pick a test server and channel, and
   click **Authorize**. You should land back on the site, signed in.
2. Click **Send a test alert**. A message should appear in the channel.
3. Enter your FPL team ID and click **Import squad**. Your players appear and are saved.
4. Tick a club or two and click **Save**.
5. Run `python main.py --subscribers` (with the settings from Part E). You should
   see 1 subscriber.
6. Alerts then arrive on their own, for matches and deadlines as they come up.

## Troubleshooting

| What you see | Likely cause |
|:-|:-|
| Discord shows "Invalid OAuth2 redirect_uri" | The redirect in Part A doesn't exactly match the site's address (check `https`, the trailing slash and the repo name) |
| "Discord didn't accept the sign-in" | The client secret is wrong or was reset, or the redirect differs. Re-run the `secrets set` command |
| Browser console shows a CORS error | `ALLOWED_ORIGIN` isn't just the site's origin. Set it again and redeploy |
| "The server isn't set up yet" | A function secret is missing (Part C) |
| "This site isn't connected to Discord yet" | `docs/config.js` still has the placeholder client ID |
| Test alert says the webhook doesn't exist | Someone deleted the webhook in Discord. Sign out and click Add to Discord again |
| FPL import says "no picks yet" | The FPL season hasn't started, or the team ID is wrong |
| Nobody gets alerts | Check the Actions run log. It prints how many subscribers it found |

## How it fits together

1. **Sign-in:** the website sends people to Discord. Discord sends back a
   one-time code, and the function swaps it for the webhook Discord created in
   the person's chosen channel. The function stores the webhook, makes a random
   edit token, and keeps only the token's hash. The browser keeps the token.
2. **Settings:** each request from the website carries that token. The function
   looks the person up by the hash and reads or saves their players and clubs.
3. **Alerts:** every 15 minutes the pipeline loads all active subscribers, fetches
   ESPN and FPL **once**, and then works out each person's alerts from that same
   data. Lineups, injuries and headlines are fetched once per run however many
   people follow the match. Each alert is sent to that person's own webhook and
   recorded in the `sent_alerts` table so nothing is sent twice.
4. **Cleanup:** if a webhook stops existing, that person is paused. "Delete my
   data" removes their row and their webhook.

## Limits to know about

- The FPL and ESPN endpoints are unofficial, so they could change.
- API-Football's free plan (100 requests a day) is shared by everyone, which
  limits how many club-injury lookups are possible as the number of people grows.
- There's no rate limiting on the function beyond Discord's own sign-in, so it
  isn't meant for a large public audience yet.
