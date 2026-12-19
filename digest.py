"""
AI News Digest: collects the week's AI news from RSS feeds and posts it to a
Discord channel through a webhook.

    python digest.py              # build the digest and post it to Discord
    python digest.py --dry-run    # build it and print it, post nothing

Environment variables:
    DISCORD_WEBHOOK_URL   required (unless --dry-run): where the digest is posted
    ANTHROPIC_API_KEY     optional: if set, Claude picks the top stories and
                          writes a short summary of each; otherwise the digest
                          is a plain list of headlines
"""

from __future__ import annotations

import argparse
import calendar
import html
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests
import yaml

ROOT = Path(__file__).parent
USER_AGENT = "ai-news-digest/1.0 (+https://github.com)"
DISCORD_DESC_LIMIT = 4000  # Discord's embed description cap is 4096; keep headroom
EMBED_COLOR = 0x5865F2


@dataclass
class Story:
    title: str
    url: str
    source: str
    published: datetime
    snippet: str


# ── Collect ──────────────────────────────────────────────────────────────────


def clean(text: str, limit: int = 400) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def entry_time(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
    return None


def download(url: str, deadline_s: float = 30, max_bytes: int = 10_000_000) -> bytes:
    """GET with a hard overall deadline, so one slow feed can't stall the run."""
    start = time.monotonic()
    with requests.get(
        url, headers={"User-Agent": USER_AGENT}, timeout=(10, 15), stream=True
    ) as resp:
        resp.raise_for_status()
        body = bytearray()
        for piece in resp.iter_content(64 * 1024):
            body += piece
            if time.monotonic() - start > deadline_s or len(body) > max_bytes:
                raise requests.Timeout(f"gave up after {deadline_s:.0f}s")
        return bytes(body)


def fetch_feed(name: str, url: str, since: datetime) -> list[Story]:
    try:
        content = download(url)
    except requests.RequestException as exc:
        print(f"  ! {name}: {exc}", file=sys.stderr)
        return []

    stories = []
    for entry in feedparser.parse(content).entries:
        published = entry_time(entry)
        if not published or published < since:
            continue
        link = entry.get("link", "").strip()
        title = clean(entry.get("title", ""), 200)
        if not link or not title:
            continue
        stories.append(
            Story(title, link, name, published, clean(entry.get("summary", "")))
        )
    print(f"  ✓ {name}: {len(stories)} new")
    return stories


def collect(config: dict) -> list[Story]:
    since = datetime.now(timezone.utc) - timedelta(days=config["lookback_days"])
    stories: list[Story] = []
    for feed in config["feeds"]:
        stories.extend(fetch_feed(feed["name"], feed["url"], since))

    # De-duplicate by URL and by near-identical titles
    seen: set[str] = set()
    unique = []
    for s in sorted(stories, key=lambda s: s.published, reverse=True):
        keys = {s.url.split("?")[0].rstrip("/"), re.sub(r"\W+", "", s.title.lower())}
        if keys & seen:
            continue
        seen |= keys
        unique.append(s)
    return unique


def round_robin(stories: list[Story], total: int, per_source: int) -> list[Story]:
    """Take the newest story from each source in turn, so every feed gets a say."""
    queues: dict[str, list[Story]] = {}
    for s in stories:  # already newest-first
        queues.setdefault(s.source, []).append(s)
    picked: list[Story] = []
    for rank in range(per_source):
        for items in queues.values():
            if rank < len(items) and len(picked) < total:
                picked.append(items[rank])
    return picked


# ── Summarize (optional, with Claude) ────────────────────────────────────────

DIGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "tldr": {
            "type": "string",
            "description": "2-3 sentences on the week's biggest themes in AI.",
        },
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "summary": {
                        "type": "string",
                        "description": "One or two sentences: what happened and why it matters.",
                    },
                },
                "required": ["id", "summary"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["tldr", "stories"],
    "additionalProperties": False,
}


def summarize_with_claude(stories: list[Story], config: dict) -> dict | None:
    """Ask Claude to pick the most important stories and summarize them.
    Returns None on any failure, so the caller can fall back to headlines."""
    try:
        import anthropic
    except ImportError:
        print("  ! anthropic package not installed; skipping AI summary", file=sys.stderr)
        return None

    listing = "\n\n".join(
        f"[{i}] {s.title}\nSource: {s.source} | {s.published:%Y-%m-%d}\n{s.snippet}"
        for i, s in enumerate(stories)
    )
    prompt = (
        f"Below are {len(stories)} AI news items from the past "
        f"{config['lookback_days']} days. Write a digest for a Discord community "
        "of people who follow AI closely.\n\n"
        f"Pick the {config['max_stories']} most significant items: new models and "
        "research results, major product launches, policy and industry moves. "
        "Skip duplicates of the same event, minor how-tos and opinion pieces. "
        "Order them most important first, refer to each by its [id], and write a "
        "plain, factual summary of each. Use only the information given; don't "
        "invent details.\n\n" + listing
    )

    try:
        client = anthropic.Anthropic()
        response = client.beta.messages.create(
            model=config["model"],
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if the model declines, the API retries on a fallback model
            output_config={
                "effort": "medium",
                "format": {"type": "json_schema", "schema": DIGEST_SCHEMA},
            },
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIError as exc:
        print(f"  ! Claude API error: {exc}; falling back to headlines", file=sys.stderr)
        return None

    if response.stop_reason in ("refusal", "max_tokens"):
        print(f"  ! Claude stopped ({response.stop_reason}); falling back", file=sys.stderr)
        return None

    text = next((b.text for b in response.content if b.type == "text"), None)
    try:
        data = json.loads(text or "")
    except json.JSONDecodeError:
        return None

    picked = [
        (stories[item["id"]], item["summary"])
        for item in data["stories"]
        if 0 <= item["id"] < len(stories)
    ][: config["max_stories"]]
    return {"tldr": data["tldr"], "picked": picked} if picked else None


# ── Format ───────────────────────────────────────────────────────────────────


def md_link(title: str, url: str) -> str:
    title = title.replace("[", "(").replace("]", ")")
    return f"[{title}]({url})"


def build_blocks(stories: list[Story], ai: dict | None, config: dict) -> list[str]:
    """Return the digest as a list of text blocks (one per story, plus intro)."""
    if ai:
        blocks = [f"**TL;DR:** {ai['tldr']}"]
        for n, (s, summary) in enumerate(ai["picked"], 1):
            blocks.append(f"**{n}. {md_link(s.title, s.url)}**\n*{s.source}*: {summary}")
        return blocks

    top = round_robin(stories, config["max_stories"], config["max_per_source"])
    by_source: dict[str, list[Story]] = {}
    for s in top:
        by_source.setdefault(s.source, []).append(s)
    return [
        f"**{source}**\n" + "\n".join(f"• {md_link(s.title, s.url)}" for s in items)
        for source, items in by_source.items()
    ]


def chunk(blocks: list[str], limit: int = DISCORD_DESC_LIMIT) -> list[str]:
    pages, current = [], ""
    for block in blocks:
        block = block[:limit]
        if current and len(current) + len(block) + 2 > limit:
            pages.append(current)
            current = ""
        current = f"{current}\n\n{block}" if current else block
    if current:
        pages.append(current)
    return pages


# ── Post ─────────────────────────────────────────────────────────────────────


def post_to_discord(webhook: str, title: str, pages: list[str]) -> None:
    for i, page in enumerate(pages):
        embed = {"description": page, "color": EMBED_COLOR}
        if i == 0:
            embed["title"] = title
        if i == len(pages) - 1:
            embed["footer"] = {"text": "Sources: RSS feeds in config.yaml"}
        payload = {"username": "AI News", "embeds": [embed]}

        for _ in range(3):
            resp = requests.post(webhook, json=payload, timeout=20)
            if resp.status_code == 429:  # rate limited: wait as Discord asks
                time.sleep(float(resp.json().get("retry_after", 1)))
                continue
            resp.raise_for_status()
            break
        time.sleep(0.5)


# ── Main ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print instead of posting")
    parser.add_argument("--config", default=ROOT / "config.yaml", type=Path)
    args = parser.parse_args()

    config = yaml.safe_load(args.config.read_text())
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not args.dry_run and not webhook:
        print("DISCORD_WEBHOOK_URL is not set (see README).", file=sys.stderr)
        return 1

    print("Fetching feeds…")
    stories = collect(config)
    if not stories:
        print("No new stories this week; nothing to post.")
        return 0

    ai = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        print("Summarizing with Claude…")
        ai = summarize_with_claude(stories[:150], config)

    today = datetime.now(timezone.utc)
    start = today - timedelta(days=config["lookback_days"])
    title = f"{config['title']}: {start:%b %d} – {today:%b %d, %Y}"
    pages = chunk(build_blocks(stories, ai, config))

    if args.dry_run:
        print(f"\n{title}\n" + "\n\n---\n\n".join(pages))
        return 0

    post_to_discord(webhook, title, pages)
    print(f"Posted {len(pages)} message(s) to Discord.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
