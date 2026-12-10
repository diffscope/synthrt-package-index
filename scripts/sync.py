#!/usr/bin/env python3
"""Rebuild the SynthRT package index from upstream GitHub release manifests.

Each upstream channel repository (diffscope/wolf, diffscope/otter) publishes one
`manifest.json` asset per release, and each manifest describes only the packages
shipped in that single release. This script walks every non-draft release of
every channel, reads each manifest, and flattens them into one entry per
(id, version) so a consumer can resolve a package without knowing which release
it came from.

A manifest states where a package comes from and how to verify it, but not what
the package provides at runtime. A package declares that inside its archive:
`desc.json` lists its inference contributions and each of those declarations
names the interface it implements and the level of that interface. Each pair is
published as one `"<interface>@<level>"` string in the optional `contracts` array
of an entry, because a consumer that knows which interfaces it hosts can rule a
package out before downloading it. The same descriptor states a one-line
`description` of the package, which becomes the optional `description` field of
the entry, and lists the other packages this one requires, which become the
optional `dependencies` array of the entry, because a consumer can check them
before installing. The descriptor and the declarations are read from the archive
with HTTP range requests, so learning all three costs a few tens of kilobytes per
package instead of the size of the archive.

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
import http.client
import json
import os
import posixpath
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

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
    "description",
    "contracts",
    "dependencies",
]

# Upstream fields that are carried through unchanged rather than reinterpreted.
PASSTHROUGH_EXAMPLE_FIELDS = ("file", "breaking", "models")

# Entry key that states which interfaces a package implements, as
# "<interface>@<level>" strings. Optional: an entry whose declarations could not
# be read carries no key at all rather than a key that reads as "provides
# nothing".
CONTRACTS_KEY = "contracts"

# Entry key that states the one-line text the package gives itself. Optional for
# the same reason: a package that states none and one whose descriptor could not
# be read both carry no key, so a consumer renders an empty line either way
# instead of being told the package has no purpose.
DESCRIPTION_KEY = "description"

# Entry key that lists what the package requires, as `{"id": ..., "version": ...}`
# objects. Optional, and carried only when the package states at least one
# requirement: a package that states none and one whose descriptor could not be
# read both carry no key, because a consumer preflighting an install has nothing
# to check either way.
DEPENDENCIES_KEY = "dependencies"

# A zip reader only needs two small regions of an archive: the end of central
# directory record near its end, and the members that record points at. Both are
# fetched by range, so a package archive is never downloaded whole.
ZIP_END_SIGNATURE = b"PK\x05\x06"
ZIP_CENTRAL_SIGNATURE = b"PK\x01\x02"

# Longest window that can still hold the end of central directory record, which
# may be followed by an archive comment of up to 65535 bytes.
ZIP_END_WINDOW = 22 + 65535

# Slack added past a member's compressed bytes when a local header is read
# together with it, because the extra field length is stated in the header itself.
ZIP_HEADER_SLACK = 1024

# Upper bound on one batched read of the declarations of a package. A package
# whose declarations are further apart than this is read member by member.
ZIP_BATCH_LIMIT = 4 * 1024 * 1024

# Attempts one range request gets before its failure is reported. The asset host
# drops a connection often enough that a single attempt would cost a whole
# package its declarations on most syncs, and a dropped connection says nothing
# about the package. A retry re-asks for the same bytes, so a failure that is
# real (a server that ignores the range header, a missing asset) still surfaces
# after the last attempt instead of being retried forever.
FETCH_ATTEMPTS = 3

# Seconds to wait before attempt two and before attempt three.
FETCH_RETRY_DELAY = 1.0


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


def fetch_range(url: str, start: int, end: int) -> bytes:
    """Read bytes [start, end] of a URL in one request.

    A server that ignores the range header answers with the whole body, which for
    a package archive is hundreds of megabytes, so that answer is refused before
    its body is read instead of being accepted as a slow full download. A refused
    range is not retried, because the answer would not change. A connection the
    asset host dropped is retried, because that one may well answer next time.
    """
    if end < start:
        raise ValueError(f"empty byte range {start}-{end}")
    request = urllib.request.Request(url)
    request.add_header("Range", f"bytes={start}-{end}")
    request.add_header("Accept-Encoding", "identity")
    request.add_header("User-Agent", "synthrt-package-index")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request) as response:
                if response.status != 206:
                    raise RuntimeError(
                        f"byte range {start}-{end} answered with status {response.status}"
                    )
                return response.read()
        except (OSError, http.client.HTTPException):
            if attempt == FETCH_ATTEMPTS:
                raise
            time.sleep(FETCH_RETRY_DELAY * attempt)
    raise AssertionError("unreachable")


def archive_members(url: str, size: int) -> list:
    """Describe the members of a remote zip from its central directory.

    The central directory is self-contained: it names every member, states its
    compression method, digest and compressed length, and locates its local
    header, so one read of it is enough to decide what to fetch next.
    """
    window = min(size, ZIP_END_WINDOW)
    tail_start = size - window
    tail = fetch_range(url, tail_start, size - 1)
    record = tail.rfind(ZIP_END_SIGNATURE)
    if record < 0:
        raise RuntimeError("no end of central directory record in the last 64 KiB")
    total, directory_size, directory_offset = struct.unpack_from("<HLL", tail, record + 10)
    if total == 0xFFFF or directory_size == 0xFFFFFFFF or directory_offset == 0xFFFFFFFF:
        raise RuntimeError("zip64 archives are not read")
    if directory_offset + directory_size > size:
        raise RuntimeError("central directory lies outside the archive")
    if directory_offset >= tail_start:
        directory = tail[directory_offset - tail_start : directory_offset - tail_start + directory_size]
    else:
        directory = fetch_range(url, directory_offset, directory_offset + directory_size - 1)

    members = []
    cursor = 0
    while cursor + 46 <= len(directory) and directory[cursor : cursor + 4] == ZIP_CENTRAL_SIGNATURE:
        method = struct.unpack_from("<H", directory, cursor + 10)[0]
        digest, compressed = struct.unpack_from("<LL", directory, cursor + 16)
        name_length, extra_length, comment_length = struct.unpack_from("<HHH", directory, cursor + 28)
        offset = struct.unpack_from("<L", directory, cursor + 42)[0]
        name = directory[cursor + 46 : cursor + 46 + name_length].decode("utf-8")
        if compressed == 0xFFFFFFFF or offset == 0xFFFFFFFF:
            raise RuntimeError(f"{name}: zip64 member headers are not read")
        members.append(
            {
                "name": name,
                "method": method,
                "crc32": digest,
                "compressed": compressed,
                "offset": offset,
            }
        )
        cursor += 46 + name_length + extra_length + comment_length
    if len(members) != total:
        raise RuntimeError(f"central directory states {total} members but describes {len(members)}")
    return members


def decode_member(member: dict, data: bytes) -> str:
    """Inflate one member and check it against the digest the central directory states."""
    if len(data) != member["compressed"]:
        raise RuntimeError(f"{member['name']}: truncated member")
    if member["method"] == 8:
        try:
            data = zlib.decompress(data, -15)
        except zlib.error as error:
            raise RuntimeError(f"{member['name']}: {error}") from error
    elif member["method"] != 0:
        raise RuntimeError(f"{member['name']}: compression method {member['method']} is not read")
    # The central directory records the CRC-32 of the inflated bytes, so a member
    # read out of a range that started at the wrong offset never decodes silently.
    if zlib.crc32(data) != member["crc32"]:
        raise RuntimeError(f"{member['name']}: CRC-32 mismatch")
    return data.decode("utf-8")


def read_member(url: str, size: int, member: dict) -> str:
    """Read and decode one member of a remote zip on its own."""
    reach = member["offset"] + 30 + len(member["name"].encode("utf-8")) + ZIP_HEADER_SLACK + member["compressed"]
    blob = fetch_range(url, member["offset"], min(reach, size) - 1)
    # The local header states its own extra field length, so one read covers the
    # header and the bytes it introduces instead of taking two round trips.
    name_length, extra_length = struct.unpack_from("<HH", blob, 26)
    start = 30 + name_length + extra_length
    return decode_member(member, blob[start : start + member["compressed"]])


def read_members(url: str, size: int, members: list) -> dict:
    """Read and decode selected members of a remote zip.

    Members that sit close together are read in one range, which is the common
    case because a packager writes its archive in path order and the declarations
    of a package sort next to each other. Members too far apart to share a range
    are read one by one, so a declaration that happens to sit beside a large model
    file is not read through it.
    """
    if not members:
        return {}
    wanted = min(member["offset"] for member in members)
    reach = max(
        member["offset"] + 30 + len(member["name"].encode("utf-8")) + ZIP_HEADER_SLACK + member["compressed"]
        for member in members
    )
    if reach - wanted > ZIP_BATCH_LIMIT:
        return {member["name"]: read_member(url, size, member) for member in members}
    chunk = fetch_range(url, wanted, min(reach, size) - 1)
    texts = {}
    for member in members:
        local = member["offset"] - wanted
        name_length, extra_length = struct.unpack_from("<HH", chunk, local + 26)
        start = local + 30 + name_length + extra_length
        texts[member["name"]] = decode_member(member, chunk[start : start + member["compressed"]])
    return texts


def archive_declarations(url: str, size: int, directory: str) -> dict:
    """Read what a package states about itself inside its archive.

    desc.json names the description of the package, lists its inference
    declarations, and lists the packages it requires. Each declaration states the
    interface it implements and the level of that interface. One read of the
    descriptor answers all three questions: the description as the package wrote
    it, every declaration joined as `"<interface>@<level>"`, the form a consumer
    names a contract with when it says which ones it hosts, and the requirements
    as id and version pairs. Contracts and dependencies keep the order the package
    declares them in. The keys are always present in the result, and each value is
    None or empty when the package states none of it.
    """
    root = directory.strip("/")
    members = {member["name"]: member for member in archive_members(url, size)}
    descriptor_name = posixpath.join(root, "desc.json")
    if descriptor_name not in members:
        raise RuntimeError(f"archive carries no {descriptor_name}")
    descriptor = json.loads(read_members(url, size, [members[descriptor_name]])[descriptor_name])

    try:
        dependencies = normalize_dependencies(descriptor.get(DEPENDENCIES_KEY), descriptor_name)
    except ValueError as error:
        warn(f"{descriptor_name}: {error}, dropped")
        dependencies = []

    description = descriptor.get(DESCRIPTION_KEY)
    if isinstance(description, str):
        description = description.strip() or None
    else:
        if description is not None:
            warn(f"{descriptor_name}: description is not a string, dropped")
        description = None

    paths = []
    for declaration in descriptor.get("contributions", {}).get("inference", []):
        path = str(declaration.get("path", "")).replace("\\", "/")
        if path:
            paths.append(posixpath.normpath(f"{root}/{path}"))
    missing = [path for path in paths if path not in members]
    if missing:
        warn(f"{directory}: desc.json names {', '.join(missing)}, which the archive does not carry")
    texts = read_members(url, size, [members[path] for path in paths if path in members])
    contracts = []
    for path in paths:
        if path not in texts:
            continue
        declaration = json.loads(texts[path])
        interface = declaration.get("interface")
        level = declaration.get("level")
        if isinstance(interface, str) and interface and isinstance(level, int):
            contracts.append(f"{interface}@{level}")
        else:
            warn(f"{path}: states no interface and level, skipped")
    return {CONTRACTS_KEY: contracts, DESCRIPTION_KEY: description, DEPENDENCIES_KEY: dependencies}


def normalize_dependencies(value, label: str) -> list:
    """Normalize a `dependencies` array into `{"id": ..., "version": ...}` objects.

    A package states its requirements in desc.json in exactly the published shape,
    so normalizing mainly drops what a consumer cannot resolve: an entry that is
    not an object, and one that states no id or no version. Both fields are
    published as strings, because a consumer compares a required version to the
    version strings of the entries it already holds. The order the package declares
    is kept, and an absent array means the package requires nothing.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("dependencies is not an array")
    dependencies = []
    for item in value:
        if not isinstance(item, dict):
            warn(f"{label}: a dependency entry is not an object, skipped")
            continue
        dependency_id = item.get("id")
        version = item.get("version")
        if (
            isinstance(dependency_id, str)
            and dependency_id.strip()
            and isinstance(version, str)
            and version.strip()
        ):
            dependencies.append({"id": dependency_id.strip(), "version": version.strip()})
        else:
            warn(f"{label}: a dependency entry states no id and version, skipped")
    return dependencies


def manifest_contracts(value, label: str) -> list:
    """Normalize a `contracts` array an upstream manifest states itself.

    The published form is one "<interface>@<level>" string per contract. An
    upstream manifest that states `{"interface": ..., "level": ...}` objects
    instead is rewritten into that form rather than published as it stands, so
    one entry shape reaches every consumer whatever the source wrote. Anything
    that names no interface or no integer level is dropped with a warning.
    """
    if not isinstance(value, list):
        raise ValueError("contracts is not an array")
    contracts = []
    for item in value:
        if isinstance(item, str):
            if "@" in item and item.split("@", 1)[0]:
                contracts.append(item)
            else:
                warn(f"{label}: contract '{item}' is not <interface>@<level>, skipped")
            continue
        if isinstance(item, dict):
            interface = item.get("interface")
            level = item.get("level")
            if isinstance(interface, str) and interface and isinstance(level, int):
                contracts.append(f"{interface}@{level}")
            else:
                warn(f"{label}: a contract entry states no interface and level, skipped")
            continue
        warn(f"{label}: a contract entry is neither a string nor an object, skipped")
    return contracts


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

    # A manifest may state the contracts, the description or the dependencies of a
    # package itself, and one that does is taken at its word, rewritten into the
    # published form. Until it does, they are read from the archive, because the
    # declaration of a package lives there rather than in the release metadata. A
    # read that fails removes those keys instead of failing the sync: the rest of
    # the entry still describes a downloadable package, and the warning stays
    # visible.
    label = f"{channel}:{entry['id']}@{entry['version']}"
    stated = package.get(CONTRACTS_KEY)
    contracts = None
    contracts_known = stated is not None
    if contracts_known:
        try:
            contracts = manifest_contracts(stated, label)
        except ValueError as error:
            warn(f"{label} contracts unusable: {error}")
            contracts_known = False

    stated_dependencies = package.get(DEPENDENCIES_KEY)
    dependencies = None
    dependencies_known = stated_dependencies is not None
    if dependencies_known:
        try:
            dependencies = normalize_dependencies(stated_dependencies, label)
        except ValueError as error:
            warn(f"{label} dependencies unusable: {error}")
            dependencies_known = False

    description = package.get(DESCRIPTION_KEY)
    if isinstance(description, str):
        description = description.strip() or None
    elif description is not None:
        warn(f"{label} description is not a string, dropped")
        description = None

    if (not contracts_known or description is None or not dependencies_known) and download_url:
        asset = assets.get(file_name) or {}
        size = asset.get("size", package.get("size"))
        directory = package.get("directory")
        if isinstance(size, int) and isinstance(directory, str) and directory:
            try:
                found = archive_declarations(download_url, size, directory)
            except (RuntimeError, ValueError, KeyError, OSError, struct.error) as error:
                warn(f"{label} package descriptor unavailable: {error}")
            else:
                if description is None:
                    description = found[DESCRIPTION_KEY]
                if not contracts_known:
                    contracts = found[CONTRACTS_KEY]
                    contracts_known = True
                if not dependencies_known:
                    dependencies = found[DEPENDENCIES_KEY]
                    dependencies_known = True
        else:
            warn(
                f"{label} package descriptor unavailable: "
                f"the manifest states no archive size or directory"
            )

    if description is not None:
        entry[DESCRIPTION_KEY] = description
    if contracts_known:
        entry[CONTRACTS_KEY] = contracts
    # A package that requires nothing and one whose requirements could not be read
    # both carry no key, so a consumer sees nothing to check rather than an empty
    # list it could mistake for a satisfied requirement.
    if dependencies:
        entry[DEPENDENCIES_KEY] = dependencies

    # Preserve everything upstream sent that we did not normalize ourselves.
    # contracts, description and dependencies are never passed through verbatim:
    # their shape is this script's, so a stated value was rewritten above or
    # dropped there.
    for key in sorted(package):
        if key not in entry and key not in (CONTRACTS_KEY, DESCRIPTION_KEY, DEPENDENCIES_KEY):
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
