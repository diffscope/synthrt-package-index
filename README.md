# synthrt-package-index

Package index for the [synthrt](https://github.com/diffscope/synthrt) release channels.

[中文](docs/README.zh_CN.md)

synthrt loads packages, and the packages come from release pages: [wolf](https://github.com/diffscope/wolf) publishes language resources and G2P modules, [otter](https://github.com/diffscope/otter) publishes analysis models. Each release carries a `manifest.json` next to its archives, but that manifest describes only the packages of that single release. A consumer that wants to know what is available across every release has to walk the releases itself, which means one API round trip per channel and a different tag naming scheme per channel.

This repository holds the result of that walk as plain JSON. An editor reads one small file to learn which channels exist, then one file per channel to learn which package versions exist and what each version declares. Nothing here is fetched at build time, and nothing here is a program.

## This repository contains metadata only

No archives are stored here, and none are mirrored. Every `downloadUrl` points at the GitHub release asset on the upstream channel repository. This repository is a cache of release metadata in a convenient shape, not a distribution channel and not a fallback mirror.

## Data sources

| Channel | Repository | Tag scheme | Release assets |
| --- | --- | --- | --- |
| `wolf` | [diffscope/wolf](https://github.com/diffscope/wolf) | `lang-v1.0.0.0` (four-segment) | `manifest.json` plus one zip per package |
| `otter` | [diffscope/otter](https://github.com/diffscope/otter) | `models-v0.1` (trailing zeros dropped) | `manifest.json` plus one zip per package |

The tag schemes differ between channels and within a channel may change, so nothing in the index is derived from parsing a tag. Versions come from the `version` field the release manifest declares, and `sourceRelease` carries the tag verbatim because the download URL depends on its exact text.

## Files

```
index.json            root index: which channels exist and where their files are
wolf.json             every wolf package version across every wolf release
otter.json            every otter package version across every otter release
scripts/sync.py       regenerates the three files above from upstream
docs/README.zh_CN.md  Chinese translation of this file
```

## Schema

### `index.json`

The only file a consumer needs in order to discover channels. It does not list packages.

| Field | Meaning |
| --- | --- |
| `schemaVersion` | Integer, currently `1`. Bumped when a change is not backward compatible. |
| `ref` | Branch the `url` fields point at. |
| `channels[]` | One entry per channel, sorted by `name`. |
| `channels[].name` | Channel name, matching the file name. |
| `channels[].file` | Channel file name, relative to this repository root. |
| `channels[].url` | Canonical raw URL of that file at `ref`. |
| `channels[].repository` | Upstream repository in `owner/name` form. |
| `channels[].updatedAt` | Newest upstream publish time among the releases this channel's package list was built from. |
| `channels[].latestRelease` | Tag of the newest release, including one that contributed no packages. |
| `channels[].releaseCount` | Number of non-draft releases seen upstream. |
| `channels[].packageCount` | Number of distinct package ids. |
| `channels[].versionCount` | Number of package version entries. Equal to `packageCount` until a package appears in more than one release. |
| `channels[].warningCount` | Length of that channel file's `warnings` array. |
| `channels[].sha256` | SHA-256 of the channel file's exact bytes, so a consumer can detect a corrupted or truncated fetch. |

### `<channel>.json`

| Field | Meaning |
| --- | --- |
| `schemaVersion` | Integer, currently `1`. |
| `channel` | Channel name, same as the file name. |
| `source` | Upstream `repository`, plus the `releasesApi` and `releasesPage` URLs. |
| `updatedAt` | Newest `publishedAt` among releases that carried a manifest. `null` when none did. |
| `latestRelease` | Tag of the newest non-draft release. `releases[0]` is the same release with its details. |
| `releaseCount` | Number of non-draft releases seen upstream. |
| `packageCount` | Number of distinct package ids in `packages`. |
| `versionCount` | Number of entries in `packages`. |
| `warnings` | Sorted, human-readable gaps found while building this file. Empty means nothing was skipped. |
| `releases[]` | Every non-draft release, newest first, whether or not it contributed packages. |
| `packages[]` | Every package version, sorted by `id`, then newest version first within an id. |

`releases[]` entries carry `tag`, `name`, `publishedAt`, `channelUrl`, `manifestPresent`, `bundleVersion` and `packageCount`. A release with `manifestPresent: false` contributed nothing and is listed only so the gap is visible.

`packages[]` entries carry the fields a consumer needs to download and verify an archive:

| Field | Meaning |
| --- | --- |
| `id` | Package id, for example `wolf/g2p-multi` or `otter/rmvpe`. Stable across versions. |
| `version` | Version string as the release manifest declares it. |
| `compatVersion` | Lowest version this one stays compatible with, as the manifest declares it. |
| `channel` | Channel name, so an entry stays self-describing once merged with other channels. |
| `channelUrl` | HTML URL of the release the entry came from. |
| `downloadUrl` | Absolute URL of the archive asset. Resolve nothing against it. |
| `sha512` | Lowercase hexadecimal SHA-512 of the archive. |
| `size` | Archive size in bytes. |
| `directory` | Directory name the release gives the package. Advisory: the real install target comes from the `desc.json` inside the archive. |
| `publishedAt` | Publish time of `sourceRelease`. |
| `sourceRelease` | Tag the entry came from, verbatim. |
| `description` | Optional. The one line of text the package states for itself in its `desc.json`, for example `"Mandarin G2P resources."`. Absent when the package states none or its descriptor could not be read. |
| `contracts` | Optional. The interfaces the package implements, as `"<interface>@<level>"` strings, for example `"org.openvpi.otter.inference.F0@1"`. Empty when the package declares none, absent when its declarations could not be read. |
| `dependencies` | Optional. The packages this version requires, as `{"id": ..., "version": ...}` objects, for example `{"id": "wolf/g2p-pinyin", "version": "1.0.0.0"}`. Absent when the package requires none or its descriptor could not be read. |

Entries also carry anything else the upstream manifest entry declared, unchanged and uninterpreted. Today that is `file` (the asset file name) on both channels, `breaking` (a boolean) on wolf, and `models` (a map of inner file names to SHA-512 digests) on otter. `description`, `contracts` and `dependencies` are never among those extras: their shape is the index's own, so a manifest that stated one was rewritten or dropped by the script rather than passed through. A consumer that does not understand an extra field can ignore it. `breaking` and `models` are carried through rather than dropped so that a future consumer does not need this index to change before it can use them.

### `description`

`description` is the text a package gives itself in its `desc.json`, for example `"Mandarin G2P resources."` or `"Passthrough language for text that carries no linguistic content."`. A consumer shows it as the one-line summary of a row, so it is published as the package wrote it, with only surrounding whitespace removed.

It is optional, and for the same two reasons `contracts` is: a package may state none, and the descriptor may be unreadable. Those two cases are one case here, because either way there is no text to show, so the key is absent rather than empty. `description` adds no traffic of its own: it is read from the same descriptor the contracts come from, in the same range request.

Nothing guarantees that the text names the package rather than the project it belongs to, nor that it is unique across entries. One channel's packages currently share it: every otter package states the same sentence there, because those package declarations state none of their own and the packaging script fills in the project tagline. A consumer must not use `description` as a name or as an identity. `id` is the identity.

### `contracts`

`contracts` is the field that lets an entry answer a question the release manifest cannot: whether this version is usable by a consumer that hosts a given set of interfaces. A package declares it inside its archive. `desc.json` lists the package's inference contributions, and the declaration each of those points at states the `interface` it implements and the `level` of that interface, for example `org.openvpi.otter.inference.F0` at level `1`.

The declarations are small next to the model files they sit beside, so the script reads them with HTTP range requests: one read of the archive's central directory, then one per declaration. Learning the contracts of a 300 MB package moves a few tens of kilobytes, not the archive. Each contract is written `<interface>@<level>`, the form a consumer names one in when it states which contracts it hosts, so reading the array needs no nested shape decoded. `contracts` stays optional because that read can fail. An absent key means the index does not know what the package provides, which is different from an empty list, and the script prints the reason as a warning when it builds the file. If an upstream manifest ever states `contracts` itself, that value is taken as it stands, rewritten into the same string form, and the archive is not read.

Only inference contributions become contracts. A package that contributes something other than an inference states that elsewhere, not here.

### `dependencies`

`dependencies` is the field that lets a consumer check what a version needs before downloading it. A package states the other packages it requires in the `dependencies` array of its `desc.json`, as objects naming a package `id` and the `version` it is required at, for example `wolf/g2p-pinyin` at `1.0.0.0`. Each requirement is published with that shape and in the order the package declares it.

The array comes from the same descriptor that answers `contracts` and `description`, in the same range request, so it adds no traffic of its own. Both fields are published as strings, because a consumer compares a required version against the version strings of the entries it already holds. A requirement that names no id or no version is dropped with a warning.

The key is absent when the package states no requirement and when its descriptor could not be read, rather than being published as an empty array, because a consumer has nothing to check in either case. A failed read prints a warning when the file is built, like any other gap. If an upstream manifest ever states `dependencies` itself, that value is taken as it stands, rewritten into the same object form, and the archive is not read.

## Manual sync

There is no scheduled workflow. The files are regenerated by hand:

```bash
python3 scripts/sync.py
```

The script reads every non-draft release of every channel listed at the top of the file, fetches each `manifest.json`, reads the declarations each package archive carries, rebuilds the three JSON files, and prints a per-channel summary. Adding a channel is one entry in `CHANNELS`. A range request the asset host drops is retried before the package is reported as unreadable, because a dropped connection says nothing about the package.

To see whether the checked-in files are out of date without writing anything:

```bash
python3 scripts/sync.py --check
```

That exits `0` when they match, `1` when they do not.

### Requirements

Python 3.9 or newer, and no third-party packages. The script uses the `gh` CLI when it is on `PATH`, because that reuses an existing login and a higher rate limit. Otherwise it calls the GitHub REST API directly, unauthenticated unless `GH_TOKEN` or `GITHUB_TOKEN` is set:

```powershell
$env:GH_TOKEN = gh auth token
python scripts/sync.py
```

Only reads are performed against the upstream API. The script never contacts this repository, so committing and pushing stay separate, deliberate steps.

### Determinism

Nothing in the output depends on when the script ran. There is no generated-at timestamp, every timestamp is copied from upstream release metadata, and every collection is sorted before it is written. Running the script twice against unchanged upstream state produces byte-identical files, so `git status` stays clean and a real diff means a real upstream change. `.gitattributes` pins line endings to LF so a checkout on Windows does not create spurious changes.

If you need to know when a sync was run, use the commit time of the sync commit. That is why the files do not carry the current time themselves.

## Known gaps

The `warnings` array in each channel file is the authoritative list, and `index.json` exposes its length per channel. It holds one entry per release that was skipped for having no `manifest.json` asset, and one per package id that appears at the same version in more than one release.

Both channels currently report zero warnings: every non-draft release carries a `manifest.json`, and no package version appears twice.

The upstream release manifests state neither contracts, descriptions nor dependencies, so every sync reads all three out of the archives. That is the only place the information exists today, and it is why `contracts`, `description` and `dependencies` are optional. A channel repository that stated them in its release manifest would let this script skip those reads and make the keys unconditional, but that is a change upstream rather than here.

Every otter package currently states the same `description`. Those package declarations state none of their own, so otter's packaging script fills in the tagline of the project, and the summary of an otter row therefore names the runtime rather than the analyzer. Descriptions are per package as soon as the declarations carry their own text.

Two things this index deliberately does not solve:

- **Withdrawn packages stay listed.** An entry is dropped only when the release that published it is deleted or turned back into a draft. If a package is simply no longer included in a newer release, its older version remains in the index, because the archive is still downloadable. A consumer that wants only the packages of the current bundle should compare `sourceRelease` against `latestRelease`.
- **Versions are not compared here.** Entries within an id are ordered newest first, but deciding which version to install is left to the consumer, which may need a specific `compatVersion` range rather than the newest.

## Consuming the index

A consumer typically does three things: read `index.json` to learn the channel list, fetch each channel file, then pick a version per id.

```
GET https://raw.githubusercontent.com/diffscope/synthrt-package-index/dev/index.json
GET <channels[i].url>            -> wolf.json / otter.json
```

Then, per package id, choose an entry from `packages[]` and download `downloadUrl`, rejecting the result unless its SHA-512 and size match `sha512` and `size`. Filter by `compatVersion` first when the consumer has a required version, because the newest version of an id is not necessarily compatible. Filter by `contracts` when the reason for installing is that the package implements a particular interface: a version that does not declare the interface cannot be made usable by installing it, so it is worth rejecting before the download rather than after it. Read `dependencies` when the consumer wants to confirm that what a version needs is installed or obtainable, so a missing requirement is found before the download instead of after it.

Six details are easy to get wrong:

- `downloadUrl` is already absolute. Do not resolve it, or `file`, against the URL the channel file was fetched from.
- An id may appear more than once with different versions, so do not assume one entry per id. The array is sorted by id and, within an id, newest version first, so it is not ordered by version across the whole array.
- `ref` in `index.json` names the branch these files are currently published on. Treat the raw URLs as the entry point rather than hard-coding `dev`, because this index is still under development and the published branch will change to `main` when it stabilizes.
- An absent `contracts` key means the index does not know what the package provides, which is not the same as the package providing nothing. A consumer that needs a given interface should read a missing key as "cannot confirm", never as "provides nothing".
- `description` is a line of text for a row, not a name and not an identity. Two entries may carry the same text, and the key may be absent, so a consumer falls back to `id` for the header of a row and shows no summary instead of inventing one.
- An absent `dependencies` key means the package states no requirement, or the index could not read its descriptor. The two are one case for a consumer, which has nothing to check either way. The index does not publish an empty array, so a present key always lists at least one requirement.

### A channel file is not a release manifest

A `<channel>.json` file is not shaped like the `manifest.json` a release publishes, and a reader built for one will not read the other correctly. Two differences matter:

- A release manifest has a top-level `bundleVersion`, because it describes exactly one bundle. A channel file aggregates many releases, so there is no single bundle version to report: it has `schemaVersion` and `latestRelease` instead, with per-release `bundleVersion` inside `releases[]`.
- A release manifest names its archives by bare file name, expecting the reader to resolve them against the manifest URL, which works because the manifest sits next to its archives. Entries here span several release directories, so each one carries its own absolute `downloadUrl`.

Both differences exist on purpose. Resolving a bare file name against the channel file's own URL would silently produce URLs under `/dev/` that 404, so a reader that expects a release manifest should fail loudly on `bundleVersion` rather than half-succeed. Adapter code should map an entry straight onto whatever local package record the consumer already has, taking `downloadUrl`, `sha512`, `size`, `version` and `compatVersion` as they are, `contracts` when it needs to know what the package implements, `description` when it needs a line to show, and `dependencies` when it needs to check what a version requires before installing it.
