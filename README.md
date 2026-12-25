[README.md](https://github.com/user-attachments/files/36837455/README.md)
### TL;DR

- Reuse an accepted Markdown or HTML observation only when its namespace and declared request settings match the current profile.
- Apply the shorter of the stored lifetime and the caller's current age limit, measured from local cache insertion.
- Preserve the original capture time on a hit, and keep failed refreshes separate from earlier stored content.
- Run the controlled offline demonstration first; a live cache miss needs your own service credentials and remains unverified for this article.

A result collected with main-content extraction enabled may differ from one that retains the surrounding page. A cache indexed only by URL can conceal that difference when an application changes its extraction settings.

This repository makes the reuse decision visible. A profile describes a public page request, SQLite stores accepted observations, and each fetch reports whether it reused, collected, rejected or blocked a result.

On a miss, the optional collector uses the [Nstdata Crawl Python SDK](https://docs.nstdata.io/docs/sdks/python/overview). The cache, age policy and decision records are local project code. No provider-side cache behavior or performance improvement is assumed.

## Reproduce the seven cache decisions

The offline demo exercises reuse with an original fictional guide and a controlled clock.

Install Python 3.10 or later and the pinned dependency in an isolated environment. These commands are for macOS and Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The dependency is `nstdata-ai-crawl==1.0.1`. Local tests and actual SDK requests against an original loopback HTTP fixture were executed. Valid-key service collection has not been executed for this article.

Run the demonstration from the repository root:

```bash
python cache.py demo --out runs/demo
```

Its observed summary is:

```json
{"mode": "offline-demo", "scenarios": 7, "collector_calls": 5, "hits": 1, "stored_observations": 4, "cache": {"entries": 3, "namespaces": ["another-demo", "demo-public-docs"], "max_entries_for_this_writer": 50}}
```

The demonstration does not contact the service. Its collector is a local fixture function, and the seven scenarios deliberately use controlled observation times. Inspect the committed [decision table](examples/demo/report.md), [JSON report](examples/demo/report.json) and [SQLite state fixture](examples/demo/cache.sqlite).

The examples cover a cold miss, a hit, changed extraction settings, a changed namespace, expiry, an unsuccessful page and a clock that moves behind the stored time. Five fixture collection calls produce four accepted insertions. Replacing an expired entry leaves three distinct entries in the final database.

## Define the request that an entry represents

[profile.json](profile.json) names a namespace, URL, output format and supported extraction options.

The URL must use HTTP or HTTPS and contain no embedded credentials or fragment. The format is `markdown` or `html`. The supported options are `onlyMainContent`, `targetSelector` and `removeSelectors`; the tool rejects unknown fields rather than silently ignoring them.

`onlyMainContent` defaults to true. The other options are omitted unless supplied. The code constructs the actual SDK request with a 60,000 ms task timeout, then serializes that request together with a schema version and namespace. Object keys are sorted for a stable representation, while list order and literal URL values remain intact.

Consequently, differently ordered dictionary keys produce the same identity. A changed format, selector, removal list or explicit false main-content setting produces a different identity. An omitted main-content option matches its explicit true default because both create the same request.

The [SDK request guide](https://github.com/nstdata-ai/crawl-py/blob/main/docs/guide.md) documents the underlying request fields and content getters. Request identity in this project is deliberately narrower than an arbitrary browser session: cookies, custom headers, browser actions and personalized collection are unsupported.

## Choose a namespace for the collection context

A namespace separates entries whose external collection context should not be mixed.

Choose a different label for each workspace, environment or deliberately changed provider-default configuration. The namespace is included in the identity, but it is a caller-supplied label, not an access-control boundary or a verified provider workspace identifier.

The API key is read only when the live collector is needed. It is not part of the persisted request profile or observation. The SQLite file still contains page text and source URLs, so retain only public content you are authorized to cache and keep real cache files out of a public repository.

The URL is preserved literally, including any query string. Review the configured address for sensitive values before storing it. If an application needs authenticated content, implement and review a separate context-aware storage design rather than adding secret fields to this profile.

## Make local age limits explicit

An entry is reusable only while its local age is nonnegative and strictly less than both applicable age limits.

The stored TTL and the current `--max-age` are integer seconds from one to 86,400. A caller can shorten the acceptable window, but cannot extend the lifetime originally stored with an entry. At the expiry boundary, the result is a miss rather than a hit.

A hit keeps the observation's original `captured_at`. The new `served_at` records when the cache served it. These timestamps answer different questions and are not substituted for each other.

If a stored insertion time is later than the lookup clock, the decision becomes `blocked_clock`. The resolver does not make another collection request in that state. This catches that specific local clock anomaly; the application does not supply an independently trusted time source.

The age window describes time since local insertion. It does not prove that the origin page has not changed, nor establish whether an upstream service reused its own data.

## Admit only accepted observations

The cache stores observations only when task, HTTP and content checks all pass.

The task must be completed and explicitly successful, the target HTTP status must be a known 2xx integer, and truncation must be explicitly false. The returned format and source URL must match the profile. Content must be nonempty UTF-8 text within the 2 MiB limit, and its capture timestamp must include a timezone.

Unknown truncation, missing content and unsuccessful pages are not stored. An expired entry is not silently served when its refresh fails. The result instead records `not_cached`, leaving the earlier entry available only as an earlier database record.

SQLite stores the serialized request, insertion time, TTL, selected observation fields and a digest of the text. The lookup verifies the stored shape and digest before reuse. The digest checks local consistency; it does not authenticate the database or source website.

The writer retains at most 50 entries by default and evicts the oldest insertion when necessary. Python's [SQLite interface](https://docs.python.org/3.12/library/sqlite3.html) supplies transactions and parameter binding. Row eviction can reuse database space; it does not promise that the database file immediately shrinks.

## Fetch through the application cache

The fetch command checks local storage before deciding whether service access is needed.

Edit the profile for a public page you are permitted to retain. Export `NSTDATA_API_TOKEN` in the same terminal when collection may be needed; `.env` files are not loaded automatically. A valid local hit can be served without a service key.

The following command can call the live service on a miss and use account credits. That authenticated path remains unverified; begin with one approved profile and inspect its result:

```bash
python cache.py fetch --profile profile.json --cache cache/public.sqlite --max-age 3600 --out runs/first
```

The output directory contains `result.json` and a content file when text was returned. It must be new for every run. The database is the deliberately mutable cache, while each exported decision is a separate observation of its use.

Inspect an existing cache without reading its body values into the report:

```bash
python cache.py inspect --cache examples/demo/cache.sqlite
```

The command prints its entry count and namespaces. The committed database is an original state fixture, not a claim that its source page is currently fresh.

## Keep the cache within its supported role

This project implements an application result cache rather than a full HTTP cache.

The [HTTP caching specification](https://www.rfc-editor.org/rfc/rfc9111) defines response-header semantics and validation behavior. This tool does not implement `Cache-Control`, `Vary`, ETag revalidation or stale-while-revalidate. It also provides no concurrent refresh coordination or automatic submission retry.

Run the tests after changing request identity, age handling or acceptance:

```bash
python -m unittest discover -s tests -v
```

The suite checks namespace separation, changed settings, expiry boundaries, shorter age limits, modified records, failed refreshes and output behavior. Five tests exercise the installed SDK through original local HTTP responses, including a storage-reference read followed by a cache hit. Those tests bind a loopback port and need no production credential.

## FAQ

**Q: Does the offline demonstration need a service key?**

No. It uses original fixture text, a controlled clock and a local collector function. Install the pinned dependency first.

**Q: Does a cache hit mean the website is unchanged?**

No. It means the stored result satisfied this application's request and local age rules.

**Q: Can a different extraction setting reuse the same entry?**

A setting that changes the serialized request gets a different identity. Explicit defaults and their omitted equivalents can match when they construct the same request.

**Q: Can a longer max-age revive an expired entry?**

It cannot extend the originally stored TTL. The resolver applies the shorter of the stored lifetime and the current limit.

**Q: Is a namespace a security permission?**

No. It is a label for separating collection contexts. Use this example only for its documented public-page scope.

**Q: What happens after an uncertain service submission?**

The failed result is not cached and the script does not automatically submit again. Inspect the original task history before deciding what to do next.
