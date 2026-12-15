#!/usr/bin/env python3
"""Minimal, secret-safe client for Buffer's public GraphQL API."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

API_URL = "https://api.buffer.com"


class BufferAPIError(RuntimeError):
    """Raised when Buffer cannot complete a requested operation."""


def graphql(query: str) -> dict[str, Any]:
    token = os.environ.get("BUFFER_API_KEY", "").strip()
    if not token:
        raise BufferAPIError(
            "BUFFER_API_KEY is not configured. Add it as a GitHub Actions repository secret; "
            "never paste it into chat or commit it to the repository."
        )
    payload = json.dumps({"query": query}).encode("utf-8")
    request = urllib.request.Request(
        API_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "linkedin-buffer-workflow/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Never log headers, tokens, or request payloads.
        detail = exc.read(1000).decode("utf-8", "replace")
        raise BufferAPIError(f"Buffer returned HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise BufferAPIError(f"Could not reach Buffer: {exc.reason}") from exc

    if not isinstance(result, dict):
        raise BufferAPIError("Buffer returned an unexpected response.")
    if result.get("errors"):
        messages = [
            str(item.get("message", "GraphQL error"))
            for item in result["errors"]
            if isinstance(item, dict)
        ]
        raise BufferAPIError("Buffer GraphQL error: " + "; ".join(messages))
    data = result.get("data")
    if not isinstance(data, dict):
        raise BufferAPIError("Buffer returned no GraphQL data.")
    return data


def discover_linkedin_profile() -> tuple[str, dict[str, Any]]:
    organizations = graphql("""
      query {
        account {
          organizations { id name }
        }
      }
    """).get("account", {}).get("organizations", [])
    if not organizations:
        raise BufferAPIError("No Buffer organization is available to this API key.")

    candidates: list[tuple[str, dict[str, Any]]] = []
    for organization in organizations:
        org_id = str(organization["id"])
        channels = graphql(f"""
          query {{
            channels(input: {{ organizationId: {json.dumps(org_id)} }}) {{
              id
              name
              service
              type
              timezone
              externalLink
              isDisconnected
              isLocked
              isQueuePaused
            }}
          }}
        """).get("channels", [])
        for channel in channels:
            if str(channel.get("service", "")).lower() == "linkedin":
                candidates.append((org_id, channel))

    requested = os.environ.get("BUFFER_LINKEDIN_CHANNEL_ID", "").strip()
    if requested:
        selected = [(org, c) for org, c in candidates if str(c.get("id")) == requested]
        if len(selected) != 1:
            raise BufferAPIError(
                "BUFFER_LINKEDIN_CHANNEL_ID does not match a LinkedIn channel in the Buffer account."
            )
        organization_id, channel = selected[0]
    else:
        profiles = [
            (org, c) for org, c in candidates
            if str(c.get("type", "")).lower() == "profile"
        ]
        if len(profiles) == 1:
            organization_id, channel = profiles[0]
        elif not profiles and len(candidates) == 1:
            organization_id, channel = candidates[0]
        elif not candidates:
            raise BufferAPIError(
                "No LinkedIn channel is connected in Buffer. Connect the personal LinkedIn profile in Buffer first."
            )
        else:
            labels = [
                f"{c.get('name')} [type={c.get('type')}, id={c.get('id')}]"
                for _, c in candidates
            ]
            raise BufferAPIError(
                "More than one LinkedIn channel is connected. Set the repository variable "
                "BUFFER_LINKEDIN_CHANNEL_ID to the personal profile's exact channel ID. "
                + "; ".join(labels)
            )

    if str(channel.get("type", "")).lower() not in {"profile", "account"}:
        raise BufferAPIError(
            f"Selected LinkedIn channel is type={channel.get('type')!r}, not a personal profile. "
            "Connect/select the personal LinkedIn profile."
        )
    if channel.get("isDisconnected"):
        raise BufferAPIError("The LinkedIn profile is disconnected from Buffer.")
    if channel.get("isLocked"):
        raise BufferAPIError("The LinkedIn profile channel is locked by Buffer.")
    if channel.get("isQueuePaused"):
        raise BufferAPIError("The LinkedIn channel's Buffer queue is paused. Resume it in Buffer before scheduling.")
    return organization_id, channel


def fetch_channel_posts(organization_id: str, channel_id: str) -> list[dict[str, Any]]:
    data = graphql(f"""
      query {{
        posts(
          first: 100
          input: {{
            organizationId: {json.dumps(organization_id)}
            filter: {{ channelIds: [{json.dumps(channel_id)}] }}
          }}
        ) {{
          edges {{
            node {{
              id
              text
              channelId
              dueAt
              sentAt
              status
              externalLink
            }}
          }}
          pageInfo {{ hasNextPage endCursor }}
        }}
      }}
    """)
    result = data.get("posts") or {}
    if result.get("pageInfo", {}).get("hasNextPage"):
        print("[WARN] More than 100 channel posts exist; only the first page was checked.")
    return [edge.get("node", {}) for edge in result.get("edges", [])]


def fetch_post(post_id: str) -> dict[str, Any]:
    data = graphql(f"""
      query {{
        post(input: {{ id: {json.dumps(post_id)} }}) {{
          id
          text
          channelId
          dueAt
          sentAt
          status
          externalLink
          assets {{ id mimeType }}
          metrics {{ type name value unit }}
          metricsUpdatedAt
        }}
      }}
    """)
    post = data.get("post")
    if not isinstance(post, dict):
        raise BufferAPIError(f"Buffer could not read back post {post_id}.")
    return post


def create_scheduled_image_post(
    *,
    channel_id: str,
    text: str,
    due_at_utc: str,
    image_url: str,
) -> dict[str, Any]:
    data = graphql(f"""
      mutation {{
        createPost(input: {{
          text: {json.dumps(text)}
          channelId: {json.dumps(channel_id)}
          schedulingType: automatic
          mode: customScheduled
          dueAt: {json.dumps(due_at_utc)}
          assets: [{{ image: {{ url: {json.dumps(image_url)} }} }}]
        }}) {{
          ... on PostActionSuccess {{
            post {{
              id
              text
              channelId
              dueAt
              status
              assets {{ id mimeType }}
            }}
          }}
          ... on MutationError {{
            message
          }}
        }}
      }}
    """)
    result = data.get("createPost") or {}
    if result.get("message"):
        raise BufferAPIError("Buffer rejected the post: " + str(result["message"]))
    post = result.get("post")
    if not isinstance(post, dict) or not post.get("id"):
        raise BufferAPIError("Buffer did not confirm creation of a scheduled post.")
    return post
