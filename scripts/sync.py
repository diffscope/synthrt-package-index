#!/usr/bin/env python3
"""Rebuild the SynthRT package index from upstream GitHub release manifests.

Each upstream channel repository (diffscope/wolf, diffscope/otter) publishes one
`manifest.json` asset per release, and each manifest describes only the packages
shipped in that single release. This script walks every non-draft release of
every channel, reads each manifest, and flattens them into one entry per
(id, version) so a consumer can resolve a package without knowing which release
it came from.

Determinism: no wall-clock value is ever written. Every timestamp in the output
is copied from upstream release metadata, and every collection is sorted before
serialization. Running the script twice against unchanged upstream state
therefore produces byte-identical files, which keeps `git status` clean.

Requires no third-party packages. Uses the `gh` CLI when it is available (it
reuses the stored login), and falls back to plain HTTPS with a token taken from
GH_TOKEN / GITHUB_TOKEN.

Usage:
    python scripts/sync.py            # rewrite the JSON files in place
    python scripts/sync.py --check    # exit 1 if the files are out of date
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

SCHEMA_VERSION = 1

# This repository, in owner/name form. Single source of truth for the URLs
# written into index.json.
INDEX_REPOSITORY = "diffscope/synthrt-package-index"

# Branch that generated `url` fields point at. Single source of truth so that
# promoting the index (for example to `main`) is a one-line change here.
PUBLISH_REF = "dev"

# Adding a channel is one entry in this list.
CHANNELS = [
    {"name": "wolf", "repository": "diffscope/wolf"},
    {"name": "otter", "repository": "diffscope/otter"},
]

# Field order of a package entry. Upstream-only fields are appended afterwards,
# so `breaking` (wolf) and `models` (otter) survive verbatim without this script
# having to know about them.
ENTRY_FIELD_ORDER = [
    "id",
    "version",
    "compatVersion",
    "channel",
    "channelUrl",
    "downloadUrl",
    "sha512",
    "size",
    "directory",
    "publishedAt",
    "sourceRelease",
]

# Upstream fields that are carried through unchanged rather than reinterpreted.
PASSTHROUGH_EXAMPLE_FIELDS = ("file", "breaking", "models")


def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def version_key(version: str) -> tuple:
    """Sort key for a dotted version, padded to four segments.

    Trailing-zero forms compare equal (`1.0` == `1.0.0.0`), which lets otter's
    shortened release tags and wolf's full four-segment tags be ordered together
    without rewriting either tag.
    """
    parts = []
    for segment in str(version).split("."):
        segment = segment.strip()
        parts.append(int(segment) if segment.isdigit() else 0)
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def fetch_json(url: str):
    """GET a URL and decode JSON, with an optional bearer token."""
    request = urllib.request.Request(url)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("User-Agent", "synthrt-package-index")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read().decode("utf-8"))


def api_get_pages(path: str) -> list:
    """Fetch a paginated GitHub API collection, preferring the gh CLI.

    All API calls in this script are reads. Nothing is written to a remote,
    which is why the gh path needs no extra confirmation.
    """
    gh = shutil.which("gh")
    if gh:
        completed = subprocess.run(
            [gh, "api", "--paginate", "--slurp", f"{path}?per_page=100"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if completed.returncode == 0:
            pages = json.loads(completed.stdout)
            if isinstance(pages, list):
                # --slurp yields a list of page payloads.
                if pages and isinstance(pages[0], list):
                    return [item for page in pages for item in page]
                return pages
        else:
            warn(f"gh api failed for {path}, falling back to HTTPS: {completed.stderr.strip()}")

    collected = []
    url = f"https://api.github.com/{path}?per_page=100"
    while url:
        request = urllib.request.Request(url)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("User-Agent", "synthrt-package-index")
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request) as response:
            collected.extend(json.loads(response.read().decode("utf-8")))
            url = None
            for part in response.headers.get("Link", "").split(","):
                if 'rel="next"' in part:
                    url = part[part.index("<") + 1 : part.index(">")]
    return collected


def build_entry(package: dict, channel: str, release: dict, assets: dict) -> dict:
    """Turn one upstream manifest package into one flat index entry."""
    source_release = release["tag_name"]
    file_name = package.get("file")
    download_url = None
    if file_name:
        asset = assets.get(file_name)
        if asset:
            download_url = asset["browser_download_url"]
        else:
            # The manifest names a file the release does not carry. Rebuild the
            # canonical URL so the entry stays usable, but flag it upstream.
            warn(f"{channel}:{source_release} manifest lists {file_name} but the release has no such asset")
            download_url = f"https://github.com/{release['_repository']}/releases/download/{source_release}/{file_name}"

    entry = {
        "id": package.get("id"),
        "version": package.get("version"),
        "compatVersion": package.get("compatVersion"),
        "channel": channel,
        "channelUrl": release["html_url"],
        "downloadUrl": download_url,
        "sha512": package.get("sha512"),
        "size": package.get("size"),
        "directory": package.get("directory"),
        "publishedAt": release["published_at"],
        "sourceRelease": source_release,
    }
    if entry["id"] is None or entry["version"] is None:
        raise SystemExit(f"error: {channel}:{source_release} manifest entry missing id or version")

    # Preserve everything upstream sent that we did not normalize ourselves.
    for key in sorted(package):
        if key not in entry:
            entry[key] = package[key]
    return entry


def build_channel(channel: dict) -> dict:
    """Aggregate every release of one channel into a single document."""
    name = channel["name"]
    repository = channel["repository"]
    releases = api_get_pages(f"repos/{repository}/releases")

    release_records = []
    entries = []
    warnings = []

    # Newest first upstream; keep that order for the release log, then sort
    # package entries independently.
    releases = [r for r in releases if not r.get("draft")]
    releases.sort(key=lambda r: (r.get("published_at") or "", r["tag_name"]), reverse=True)

    for release in releases:
        release["_repository"] = repository
        assets = {asset["name"]: asset for asset in release.get("assets", [])}
        record = {
            "tag": release["tag_name"],
            "name": release.get("name"),
            "publishedAt": release.get("published_at"),
            "channelUrl": release["html_url"],
            "manifestPresent": "manifest.json" in assets,
            "bundleVersion": None,
            "packageCount": 0,
        }

        if not record["manifestPresent"]:
            # Requirement: skip releases without a manifest and surface the gap.
            message = f"{name}:{release['tag_name']} has no manifest.json asset, skipped"
            warn(message)
            warnings.append(message)
            release_records.append(record)
            continue

        manifest = fetch_json(assets["manifest.json"]["browser_download_url"])
        record["bundleVersion"] = manifest.get("bundleVersion")
        for package in manifest.get("packages", []):
            entries.append(build_entry(package, name, release, assets))
        record["packageCount"] = len(manifest.get("packages", []))
        release_records.append(record)

    # id ascending, then newest version first so a naive consumer reading the
    # list top-down still sees the preferred version of each id first.
    entries.sort(key=lambda e: (e["id"], tuple(-p for p in version_key(e["version"]))))

    duplicates = {}
    for entry in entries:
        key = (entry["id"], entry["version"])
        duplicates[key] = duplicates.get(key, 0) + 1
    for (package_id, version), count in sorted(duplicates.items()):
        if count > 1:
            message = f"{name}:{package_id}@{version} appears in {count} releases"
            warn(message)
            warnings.append(message)

    if len({e["id"] for e in entries}) != len(entries):
        pass  # multiple versions per id is supported by design

    # updatedAt describes how fresh the package list is, so it comes from the
    # releases that actually contributed packages, not from the wall clock.
    manifest_timestamps = [r["publishedAt"] for r in release_records if r["manifestPresent"] and r["publishedAt"]]
    updated_at = max(manifest_timestamps) if manifest_timestamps else None

    return {
        "schemaVersion": SCHEMA_VERSION,
        "channel": name,
        "source": {
            "repository": repository,
            "releasesApi": f"https://api.github.com/repos/{repository}/releases",
            "releasesPage": f"https://github.com/{repository}/releases",
        },
        "updatedAt": updated_at,
        "latestRelease": release_records[0]["tag"] if release_records else None,
        "releaseCount": len(release_records),
        "packageCount": len({e["id"] for e in entries}),
        "versionCount": len(entries),
        "warnings": sorted(warnings),
        "releases": release_records,
        "packages": entries,
    }


def serialize(document: dict) -> bytes:
    """Stable JSON bytes: fixed key order, two-space indent, LF, trailing newline."""
    text = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=False)
    return (text + "\n").encode("utf-8")


def build_root(channel_documents: dict) -> dict:
    """Point at every channel file and record its content hash."""
    channels = []
    for channel in CHANNELS:
        name = channel["name"]
        payload = channel_documents[name]["_bytes"]
        document = channel_documents[name]["document"]
        channels.append(
            {
                "name": name,
                "file": f"{name}.json",
                "url": f"https://raw.githubusercontent.com/{INDEX_REPOSITORY}/{PUBLISH_REF}/{name}.json",
                "repository": channel["repository"],
                "updatedAt": document["updatedAt"],
                "latestRelease": document["latestRelease"],
                "releaseCount": document["releaseCount"],
                "packageCount": document["packageCount"],
                "versionCount": document["versionCount"],
                "warningCount": len(document["warnings"]),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    channels.sort(key=lambda c: c["name"])
    return {
        "schemaVersion": SCHEMA_VERSION,
        "name": "synthrt-package-index",
        "description": "Index of SynthRT package channels. Contains metadata only, no binaries.",
        "repository": f"https://github.com/{INDEX_REPOSITORY}",
        "ref": PUBLISH_REF,
        "channels": channels,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Rebuild the SynthRT package index.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="do not write; exit 1 if generated content differs from what is on disk",
    )
    args = parser.parse_args()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    documents = {}
    for channel in CHANNELS:
        document = build_channel(channel)
        documents[channel["name"]] = {"document": document, "_bytes": serialize(document)}

    outputs = {f"{name}.json": documents[name]["_bytes"] for name in documents}
    root = build_root(documents)
    outputs["index.json"] = serialize(root)

    stale = []
    for file_name, payload in sorted(outputs.items()):
        path = os.path.join(repo_root, file_name)
        current = None
        if os.path.exists(path):
            with open(path, "rb") as handle:
                current = handle.read()
        if current == payload:
            continue
        stale.append(file_name)
        if not args.check:
            with open(path, "wb") as handle:
                handle.write(payload)

    for channel in CHANNELS:
        document = documents[channel["name"]]["document"]
        print(
            f"{channel['name']}: {document['packageCount']} package id(s), "
            f"{document['versionCount']} version entry(ies) "
            f"from {document['releaseCount']} release(s), "
            f"{len(document['warnings'])} warning(s)"
        )

    if args.check:
        if stale:
            print(f"out of date: {', '.join(stale)}", file=sys.stderr)
            return 1
        print("up to date")
        return 0

    if stale:
        print(f"wrote: {', '.join(stale)}")
    else:
        print("no changes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
