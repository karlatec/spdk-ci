#!/usr/bin/env python3

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

GERRIT_CHANGES_URL = "https://review.spdk.io/changes/"
GERRIT_DPDK_URL = "https://review.spdk.io/spdk/dpdk"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spdk-path", type=Path, required=True)
    parser.add_argument("--topic", required=True)
    return parser.parse_args()


def run_git(repository: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repository), *args],
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def get_topic_changes(topic: str) -> list[dict[str, Any]]:
    # Manual handling of the requests and responses - Github-hosted
    # runners don't have requests or pygerrit2 installed.

    # Bit of an overkill for possible topics containing " " or \.
    quoted_topic = topic.replace("\\", "\\\\").replace('"', '\\"')

    query = f'project:spdk/dpdk status:open -is:private topic:"{quoted_topic}"'
    parameters = [("q", query), ("o", "ALL_REVISIONS"), ("n", 500)]
    url = f"{GERRIT_CHANGES_URL}?{urlencode(parameters)}"

    with urlopen(url) as response:
        body = response.read().decode()
    if not body.startswith(")]}'\n"):
        raise ValueError("Gerrit response is missing its XSSI prefix")

    changes = json.loads(body.removeprefix(")]}'\n"))
    if not changes:
        print(
            f"::warning::No open DPDK changes found for topic {topic}. "
            "The workflow might fail if the dpdk submodule gitlink is updated, "
            "but there's no change with corresponding topic created in Gerrit."
            )
        return []
    if not isinstance(changes, list):
        raise ValueError("Gerrit topic query did not return a change list")
    if any(change.get("_more_changes") is True for change in changes):
        raise ValueError("Gerrit topic query was truncated; refusing an incomplete checkout")
    return changes


def get_revision_ref(revisions: Any, revision: Any) -> str | None:
    if not isinstance(revisions, dict) or not isinstance(revision, str):
        return None
    revision_info = revisions.get(revision)
    if not isinstance(revision_info, dict):
        return None
    ref = revision_info.get("ref")
    return ref if isinstance(ref, str) else None


def get_topic_refs(changes: list[dict[str, Any]], gitlink: str) -> list[str]:
    matching_refs = {
        ref
        for change in changes
        if (ref := get_revision_ref(change.get("revisions"), gitlink)) is not None
    }
    refs = set(matching_refs)
    if not matching_refs:
        print(
            f"No DPDK revision in the topic matches gitlink {gitlink}; "
            "fetching current topic refs only."
        )
    for change in changes:
        current_ref = get_revision_ref(
            change.get("revisions"),
            change.get("current_revision"),
        )
        if current_ref is not None:
            refs.add(current_ref)
    return sorted(refs)


def fetch_topic_refs(spdk_path: Path, topic: str) -> None:
    gitlink = run_git(spdk_path, "rev-parse", "HEAD:dpdk")
    changes = get_topic_changes(topic)

    for ref in get_topic_refs(changes, gitlink):
        if not ref.startswith("refs/"):
            raise ValueError(f"Unexpected Gerrit ref: {ref}")
        run_git(
            spdk_path / "dpdk",
            "fetch",
            GERRIT_DPDK_URL,
            f"{ref}:refs/remotes/gerrit/{ref.removeprefix('refs/')}",
        )


def main() -> int:
    args = parse_args()
    try:
        fetch_topic_refs(args.spdk_path, args.topic)
    except (OSError, URLError, ValueError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"Failed to fetch DPDK topic {args.topic}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
