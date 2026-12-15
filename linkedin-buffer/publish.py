#!/usr/bin/env python3
"""Validate the public image assets, schedule two posts in Buffer, then read them back."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from buffer_api import (
    BufferAPIError,
    create_scheduled_image_post,
    discover_linkedin_profile,
    fetch_channel_posts,
    fetch_post,
)

ROOT = Path(__file__).resolve().parents[1]
QUEUE_FILE = ROOT / "linkedin-buffer" / "queue.json"
LOG_FILE = ROOT / "linkedin-buffer" / "publish_log.json"
REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "wondxpt/wondxpt")
ASSET_SHA = os.environ.get("ASSET_COMMIT_SHA", "").strip()
DRY_RUN = os.environ.get("DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}


def parse_time(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"schedule_at must include a timezone offset: {value}")
    return parsed


def as_utc(value: str) -> str:
    return parse_time(value).astimezone(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value)).strip("-").lower()[:64] or "linkedin-post"


def verify_image(url: str) -> None:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "linkedin-buffer-workflow/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if response.status != 200 or "image/jpeg" not in content_type:
                raise RuntimeError(f"Image URL is not publicly available as JPEG (status={response.status}, type={content_type}).")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Image URL returned HTTP {exc.code}: {url}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not verify image URL: {exc.reason}") from exc


def load_log() -> dict[str, Any]:
    if not LOG_FILE.exists():
        return {"schema_version": 1, "runs": [], "posts": []}
    value = json.loads(LOG_FILE.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("publish_log.json is not a JSON object; refusing to overwrite it.")
    value.setdefault("schema_version", 1)
    value.setdefault("runs", [])
    value.setdefault("posts", [])
    return value


def find_duplicate(existing: list[dict[str, Any]], text: str, due_at_utc: str) -> dict[str, Any] | None:
    target = parse_time(due_at_utc).astimezone(dt.timezone.utc).replace(microsecond=0)
    for item in existing:
        if str(item.get("text", "")).strip() != text.strip() or not item.get("dueAt"):
            continue
        actual = parse_time(str(item["dueAt"])).astimezone(dt.timezone.utc).replace(microsecond=0)
        if actual == target:
            return item
    return None


def main() -> int:
    if not ASSET_SHA:
        raise RuntimeError("ASSET_COMMIT_SHA is missing. Image files must be committed before scheduling.")
    queue = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    week_start = str(queue.get("week_start", "")).strip()
    items = queue.get("posts", [])
    if queue.get("status") != "ready" or not week_start or len(items) != 2:
        raise RuntimeError("queue.json must have status=ready and exactly two posts.")
    if any(item.get("status") != "ready" for item in items):
        raise RuntimeError("Both post entries must be marked ready.")

    organization_id, channel = discover_linkedin_profile()
    channel_id = str(channel["id"])
    existing = fetch_channel_posts(organization_id, channel_id)
    now = dt.datetime.now(dt.timezone.utc)
    log = load_log()
    run = {
        "at": now.isoformat(timespec="seconds"),
        "week_start": week_start,
        "mode": "dry_run" if DRY_RUN else "live",
        "channel": {"id": channel_id, "name": channel.get("name"), "type": channel.get("type")},
        "items": [],
    }

    for item in items:
        post_key = str(item.get("post_key", "")).strip()
        text = str(item.get("text", "")).strip()
        schedule_at = str(item.get("schedule_at", "")).strip()
        if not post_key or not text or not schedule_at:
            raise RuntimeError("Each post requires post_key, text and schedule_at.")
        if len(text) > 2900:
            raise RuntimeError(f"{post_key}: text exceeds the 2,900-character safety limit.")

        due_at = as_utc(schedule_at)
        due_dt = parse_time(due_at)
        if due_dt <= now + dt.timedelta(minutes=30):
            raise RuntimeError(f"{post_key}: scheduled time must be at least 30 minutes in the future.")

        image_path = f"linkedin-buffer/assets/{week_start}/{slug(post_key)}.jpg"
        image_url = f"https://raw.githubusercontent.com/{REPOSITORY}/{ASSET_SHA}/{image_path}"
        verify_image(image_url)

        duplicate = find_duplicate(existing, text, due_at)
        if duplicate:
            result = {
                "post_key": post_key,
                "post_id": duplicate.get("id"),
                "status": duplicate.get("status"),
                "due_at": duplicate.get("dueAt"),
                "image_url": image_url,
                "action": "existing_post_reused",
            }
            print(f"[SKIP] Existing post already matches {post_key}: {duplicate.get('id')}")
        elif DRY_RUN:
            result = {
                "post_key": post_key,
                "post_id": None,
                "status": "DRY_RUN",
                "due_at": due_at,
                "image_url": image_url,
                "action": "validated_no_post_created",
            }
            print(f"[DRY RUN] Validated {post_key} for {due_at}.")
        else:
            created = create_scheduled_image_post(
                channel_id=channel_id,
                text=text,
                due_at_utc=due_at,
                image_url=image_url,
            )
            post_id = str(created["id"])
            verified = fetch_post(post_id)
            returned_time = parse_time(str(verified.get("dueAt"))).astimezone(dt.timezone.utc).replace(microsecond=0)
            expected_time = due_dt.astimezone(dt.timezone.utc).replace(microsecond=0)
            status = str(verified.get("status", "")).lower()
            if returned_time != expected_time:
                raise RuntimeError(f"{post_key}: Buffer returned a different dueAt time after read-back.")
            if status != "scheduled":
                raise RuntimeError(f"{post_key}: Buffer read-back status is {status!r}, not scheduled.")
            if not verified.get("assets"):
                raise RuntimeError(f"{post_key}: Buffer read-back did not confirm an attached image.")
            result = {
                "post_key": post_key,
                "post_id": post_id,
                "status": status,
                "due_at": verified.get("dueAt"),
                "image_url": image_url,
                "assets": verified.get("assets", []),
                "action": "created_and_read_back",
                "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
            print(f"[OK] Scheduled {post_key}: Buffer post {post_id}.")

        run["items"].append(result)

    log["runs"].append(run)
    by_key = {str(item.get("post_key")): item for item in log["posts"]}
    for result in run["items"]:
        if result.get("post_id"):
            by_key[str(result["post_key"])] = result
    log["posts"] = list(by_key.values())
    LOG_FILE.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Wrote {LOG_FILE.relative_to(ROOT)}.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BufferAPIError, OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Publishing stopped safely: {exc}", file=sys.stderr)
        raise SystemExit(1)
