# 🤖 AI News Digest for Discord

A weekly roundup of AI news, posted to your Discord channel every Monday morning.
It needs no server and costs nothing to run: it runs on GitHub Actions.

- Pulls the past week's posts from AI labs, tech news sites and Hacker News (RSS)
- Removes duplicates and keeps any single source from taking over the list
- **Optional:** with a Claude Pro/Max plan or an Anthropic API key, Claude picks
  the top stories and writes a hook, summary and "why care" for each
- Posts the result to any Discord channel through a webhook

```
🤖 Weekly AI Digest: Dec 11 – Dec 18, 2026

🔥 Big story of the week
A punchy headline
What happened, in a sentence or two.
Why care: one sentence.
```

## Setup (about 5 minutes)

### 1. Get a copy of this repo

Click **Fork** (or **Use this template**) at the top of this page. The workflow runs
in *your* copy, using *your* secrets.

### 2. Create a Discord webhook for your channel

The webhook decides which channel the digest goes to.

1. In Discord, open the channel → **Edit Channel** (⚙️) → **Integrations** → **Webhooks**
2. Click **New Webhook**, name it (e.g. "AI News"), then **Copy Webhook URL**

> You need the *Manage Webhooks* permission on that server.

### 3. Add the webhook to GitHub

In your fork: **Settings → Secrets and variables → Actions → New repository secret**

| Name | Value | Required |
|---|---|---|
| `DISCORD_WEBHOOK_URL` | the webhook URL you copied | ✅ |
| `CLAUDE_CODE_OAUTH_TOKEN` | run `claude setup-token` on your computer | optional: AI summaries on your Claude Pro/Max plan, no extra charge (uses some of your limit; renew yearly) |
| `ANTHROPIC_API_KEY` | an API key from [console.anthropic.com](https://console.anthropic.com) | optional: AI summaries through the paid API, if you have no plan token |

Treat the webhook URL like a password: anyone who has it can post to your channel.

### 4. Turn it on and test it

1. Open the **Actions** tab of your fork and enable workflows if GitHub asks.
2. Pick **Weekly AI Digest** → **Run workflow**.
3. Check your Discord channel. 🎉

From then on it posts every **Monday at 03:00 UTC** (8:30 AM IST).

## Customizing

**Change the time:** edit the `cron` line in
[`.github/workflows/weekly-digest.yml`](.github/workflows/weekly-digest.yml).
Times are in UTC; the file has examples (e.g. `0 3 * * 1` is Monday 8:30 AM IST).

**Change the sources, length or title:** edit [`config.yaml`](config.yaml). Any
RSS or Atom feed works.

**Post to several channels:** make one webhook per channel, store them as separate
secrets, and add a step per webhook in the workflow.

## Running it locally

```bash
pip install -r requirements.txt
python digest.py --dry-run                          # prints the digest, posts nothing
DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..." python digest.py
```

Set `ANTHROPIC_API_KEY` as well to try the AI-summary version.

## How it works

```
GitHub Actions (cron, Monday)
        │
        ▼
 digest.py ── fetch RSS feeds ── keep the last 7 days ── dedupe
        │
        ├── plan token or API key?  → Claude ranks and summarizes (structured JSON)
        │                             (falls back to headlines if anything fails)
        ▼
 Discord webhook → your channel
```

## Notes

- **Cost:** GitHub Actions is free for public repos. Summaries on a plan token count
  against your plan limit; with an API key, one call a week costs a few cents.
- **60-day rule:** GitHub pauses scheduled workflows in public repos after 60 days
  with no commits. If the digest stops, re-enable it from the Actions tab or push
  any commit.
- A feed that's down is skipped with a warning; the digest still goes out.

## License

MIT
