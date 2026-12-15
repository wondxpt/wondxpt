#!/usr/bin/env python3
"""Produce a weekly Buffer LinkedIn performance and scheduling report."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

from buffer_api import BufferAPIError, discover_linkedin_profile, fetch_channel_posts, fetch_post

ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = ROOT / "linkedin-buffer" / "publish_log.json"
REPORT_FILE = ROOT / "linkedin-buffer" / "weekly_report.json"


def as_utc(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def number_or_none(value: Any):
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    start = now - dt.timedelta(days=7)
    organization_id, channel = discover_linkedin_profile()
    channel_id = str(channel["id"])
    posts = fetch_channel_posts(organization_id, channel_id)

    published: list[dict[str, Any]] = []
    scheduled: list[dict[str, Any]] = []
    metric_totals: dict[str, float] = {}
    metric_counts: dict[str, int] = {}
    unavailable_posts = 0

    for item in posts:
        status = str(item.get("status", "")).lower()
        if status == "scheduled" and item.get("dueAt"):
            if as_utc(str(item["dueAt"])) >= now:
                scheduled.append({
                    "id": item.get("id"),
                    "due_at": item.get("dueAt"),
                    "text_excerpt": str(item.get("text", ""))[:180],
                })
        elif status == "sent":
            sent_at = item.get("sentAt") or item.get("dueAt")
            if not sent_at or as_utc(str(sent_at)) < start:
                continue
            full = fetch_post(str(item["id"]))
            metrics = full.get("metrics")
            if not metrics:
                unavailable_posts += 1
            for metric in metrics or []:
                key = str(metric.get("name") or metric.get("type") or "unknown")
                value = number_or_none(metric.get("value"))
                if value is not None:
                    metric_totals[key] = metric_totals.get(key, 0.0) + value
                    metric_counts[key] = metric_counts.get(key, 0) + 1
            published.append({
                "id": full.get("id"),
                "sent_at": full.get("sentAt"),
                "status": full.get("status"),
                "external_link": full.get("externalLink"),
                "text_excerpt": str(full.get("text", ""))[:240],
                "metrics": metrics,
                "metrics_updated_at": full.get("metricsUpdatedAt"),
            })

    summary: dict[str, Any] = {}
    for key, total in metric_totals.items():
        summary[key] = {
            "total": total,
            "posts_with_value": metric_counts.get(key, 0),
        }

    report = {
        "schema_version": 1,
        "status": "complete",
        "generated_at": now.isoformat(timespec="seconds"),
        "display_timezone": "Asia/Tehran",
        "period_utc": {"from": start.isoformat(), "to": now.isoformat()},
        "channel": {
            "id": channel_id,
            "name": channel.get("name"),
            "type": channel.get("type"),
            "external_link": channel.get("externalLink"),
        },
        "published_posts": published,
        "upcoming_scheduled_posts": scheduled,
        "metrics_summary": summary,
        "metrics_posts_unavailable": unavailable_posts,
        "notes": [
            "Buffer metrics refresh once per day and may lag the source network by about 24 hours.",
            "A missing metric is unavailable/not reported, never an assumed zero.",
            "Only status=sent is counted as published; status=scheduled is not a publication.",
        ],
    }
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"[OK] Weekly report saved: {len(published)} published, "
        f"{len(scheduled)} upcoming, {unavailable_posts} published posts with no metrics yet."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BufferAPIError, OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Weekly review stopped safely: {exc}", file=sys.stderr)
        raise SystemExit(1)
