#!/usr/bin/env python3
"""An explicit application-level SQLite cache for small public-page observations."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit

MAX_BODY = 2 * 1024 * 1024


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def valid_epoch(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 4102444800:
        raise ValueError('clock value must be a finite Unix timestamp between 1970 and2100')
    return value


def valid_age(value):
    if type(value) is not int or not 1 <= value <= 86400:
        raise ValueError('max_age must be an integer from1 to86400 seconds')
    return value


def request_for(profile):
    from nstdata_ai_crawl import ScrapeRequestDto
    if not isinstance(profile, dict) or set(profile) - {'namespace', 'url', 'format', 'options'}:
        raise ValueError('unknown profile fields')
    namespace = profile.get('namespace')
    if not isinstance(namespace, str) or not namespace.strip() or len(namespace) > 80:
        raise ValueError('namespace must be a nonempty label of at most80 characters')
    url = profile.get('url')
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 32 for c in url):
        raise ValueError('URL must be text without control characters')
    parsed = urlsplit(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError('use an HTTP(S) URL without credentials or a fragment')
    if profile.get('format') not in {'markdown', 'html'}:
        raise ValueError('format must be markdown or html')
    options = profile.get('options', {})
    if not isinstance(options, dict) or set(options) - {'onlyMainContent', 'targetSelector', 'removeSelectors'}:
        raise ValueError('only public-page extraction options are supported; headers/cookies are not accepted')
    if type(options.get('onlyMainContent', True)) is not bool:
        raise ValueError('onlyMainContent must be a boolean')
    if 'targetSelector' in options and (not isinstance(options['targetSelector'], str) or not 1 <= len(options['targetSelector']) <= 200):
        raise ValueError('targetSelector must be text of1 to200 characters')
    if 'removeSelectors' in options:
        values = options['removeSelectors']
        if not isinstance(values, list) or len(values) > 10 or any(not isinstance(x, str) or not 1 <= len(x) <= 200 for x in values):
            raise ValueError('removeSelectors accepts at most10 short selector strings')
    return ScrapeRequestDto(url=url, formats=[profile['format']], onlyMainContent=options.get('onlyMainContent', True),
        targetSelector=options.get('targetSelector'), removeSelectors=options.get('removeSelectors'), timeout=60000)


def identity(profile):
    request = request_for(profile).to_dict()
    encoded = json.dumps({'schema_version': 1, 'namespace': profile['namespace'], 'request': request},
                         sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest(), encoded


def acceptable(observation, profile):
    code = observation.get('http_status')
    body = observation.get('body')
    try:
        stamp = datetime.fromisoformat(observation['captured_at'].replace('Z', '+00:00'))
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
    return (stamp.tzinfo is not None and observation.get('source_url') == profile['url'] and observation.get('format') == profile['format']
            and observation.get('status') == 'completed' and observation.get('success') is True
            and type(code) is int and 200 <= code < 300 and observation.get('truncated') is False
            and isinstance(body, str) and bool(body.strip()) and len(body.encode('utf-8')) <= MAX_BODY)


class Cache:
    def __init__(self, path, max_entries=50):
        if type(max_entries) is not int or not 1 <= max_entries <= 100:
            raise ValueError('max_entries must be from1 to100')
        self.max_entries = max_entries
        self.path = Path(path)
        exists = self.path.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        try:
            if not exists:
                with self.connection:
                    self.connection.execute('''CREATE TABLE entries(
                        cache_key TEXT PRIMARY KEY, namespace TEXT NOT NULL, request_json TEXT NOT NULL,
                        stored_epoch REAL NOT NULL, ttl_seconds INTEGER NOT NULL, observation_json TEXT NOT NULL,
                        body_sha256 TEXT NOT NULL)''')
                    self.connection.execute('PRAGMA user_version=1')
            if self.connection.execute('PRAGMA user_version').fetchone()[0] != 1:
                raise ValueError('unsupported cache schema; choose a separate database')
            self.connection.execute('SELECT cache_key, namespace, request_json, stored_epoch, ttl_seconds, observation_json, body_sha256 FROM entries LIMIT 0')
        except Exception:
            self.connection.close();raise

    def close(self):self.connection.close()
    def __enter__(self):return self
    def __exit__(self, *args):self.close()

    def get(self, profile, max_age, now):
        valid_age(max_age);valid_epoch(now)
        key, request = identity(profile)
        row = self.connection.execute('SELECT request_json, stored_epoch, ttl_seconds, observation_json, body_sha256 FROM entries WHERE cache_key=?', (key,)).fetchone()
        if row is None:return {'state': 'miss', 'key': key}
        try:
            stored = valid_epoch(row[1]);ttl = valid_age(row[2]);observation = json.loads(row[3])
            if row[0] != request or not acceptable(observation, profile):
                raise ValueError('invalid cache record')
            actual = hashlib.sha256(observation['body'].encode('utf-8')).hexdigest()
            if actual != row[4]:raise ValueError('modified content')
        except (ValueError, TypeError, KeyError, AttributeError):
            return {'state': 'corrupt', 'key': key}
        age = now - stored
        if age < 0:return {'state': 'future_entry', 'key': key}
        effective = min(ttl, max_age)
        if age >= effective:return {'state': 'expired', 'key': key, 'age_seconds': age, 'effective_max_age': effective}
        return {'state': 'hit', 'key': key, 'age_seconds': age, 'effective_max_age': effective, 'observation': observation}

    def put(self, profile, observation, ttl, now):
        valid_age(ttl);valid_epoch(now)
        if not acceptable(observation, profile):return False
        key, request = identity(profile)
        # Keep only the declared observation schema; never persist client objects or API credentials.
        clean = {name: observation.get(name) for name in ('source_url','captured_at','format','status','success','http_status','truncated','body','task_id')}
        digest = hashlib.sha256(clean['body'].encode('utf-8')).hexdigest()
        with self.connection:
            self.connection.execute('INSERT OR REPLACE INTO entries VALUES(?,?,?,?,?,?,?)',
                (key, profile['namespace'], request, now, ttl, json.dumps(clean, ensure_ascii=False), digest))
            self.connection.execute('DELETE FROM entries WHERE cache_key IN (SELECT cache_key FROM entries ORDER BY stored_epoch DESC, cache_key DESC LIMIT -1 OFFSET ?)', (self.max_entries,))
        return True

    def stats(self):
        return {'entries': self.connection.execute('SELECT COUNT(*) FROM entries').fetchone()[0],
                'namespaces': [r[0] for r in self.connection.execute('SELECT DISTINCT namespace FROM entries ORDER BY namespace')],
                'max_entries_for_this_writer': self.max_entries}


def collect(profile, client):
    from nstdata_ai_crawl import NstDataApiError
    row = dict(source_url=profile['url'], captured_at=iso(time.time()), format=profile['format'], status='error', success=False,
               http_status=None, truncated=None, body=None)
    try:
        result = client.submit_scrape_task_sync(request_for(profile))
        row.update(status=result.status, success=result.success, task_id=result.id, captured_at=iso(time.time()))
        data = result.data
        if data is not None:
            row.update(http_status=data.metadata.statusCode if data.metadata else None, truncated=data.truncated)
            code = row['http_status']
            if result.status == 'completed' and result.success is True and type(code) is int and 200 <= code < 300 and data.truncated is False:
                row['body'] = data.get_markdown() if profile['format'] == 'markdown' else data.get_html()
    except NstDataApiError as error:row['error_kind'] = error.kind
    return row


def resolve(profile, cache, max_age, collector, clock=time.time):
    checked = valid_epoch(clock());lookup = cache.get(profile, max_age, checked)
    if lookup['state'] == 'hit':
        return {'cache_state': 'hit', 'lookup': {k:v for k,v in lookup.items() if k != 'observation'}, 'stored': False,
                'served_at': iso(checked), 'observation': lookup['observation']}
    if lookup['state'] == 'future_entry':
        return {'cache_state': 'blocked_clock', 'lookup': lookup, 'stored': False, 'served_at': iso(checked), 'observation': None}
    observation = collector(profile)
    stored = cache.put(profile, observation, max_age, valid_epoch(clock()))
    return {'cache_state': 'collected' if stored else 'not_cached', 'lookup': lookup, 'stored': stored,
            'served_at': iso(valid_epoch(clock())), 'observation': observation}


def save_result(out, result):
    out = Path(out);out.mkdir(parents=True, exist_ok=False)
    (out/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if result.get('observation') and isinstance(result['observation'].get('body'), str):
        extension = 'md' if result['observation']['format'] == 'markdown' else 'html'
        (out/('content.'+extension)).write_text(result['observation']['body'], encoding='utf-8')


def demo(out):
    out = Path(out);out.mkdir(parents=True, exist_ok=False)
    profile = json.loads((Path(__file__).parent/'fixtures/profile.json').read_text())
    text = (Path(__file__).parent/'fixtures/guide.md').read_text()
    base = datetime(2026,12,25,tzinfo=timezone.utc).timestamp();now = [base];calls = []
    def collector(current):
        calls.append(current['url'])
        return dict(source_url=current['url'], captured_at=iso(now[0]), format=current['format'], status='completed',success=True,
                    http_status=503 if current['url'].endswith('/unavailable') else 200, truncated=False, body=text)
    cases=[('cold',0,profile),('reuse',30,profile),('different-settings',35,dict(profile,options={'onlyMainContent':False})),
           ('different-namespace',36,dict(profile,namespace='another-demo')),('expired',61,profile),
           ('failed-page',62,dict(profile,url='https://docs.example.test/unavailable')),('clock-backwards',50,profile)]
    records=[]
    with Cache(out/'cache.sqlite') as cache:
        for name, offset, current in cases:
            now[0] = base+offset
            result = resolve(current, cache, 60, collector, lambda:now[0])
            records.append({'case':name,'cache_state':result['cache_state'],'lookup_state':result['lookup']['state'],'stored':result['stored'],
                            'captured_at':result['observation']['captured_at'] if result['observation'] else None,'served_at':result['served_at']})
        summary={'mode':'offline-demo','scenarios':len(records),'collector_calls':len(calls),'hits':sum(x['cache_state']=='hit' for x in records),
                 'stored_observations':sum(x['stored'] for x in records),'cache':cache.stats()}
    (out/'report.json').write_text(json.dumps({'summary':summary,'decisions':records},indent=2)+'\n')
    (out/'report.md').write_text('# Explicit cache decisions\n\nOriginal fictional data and a controlled local clock. No service requests occurred.\n\n'
        +'| Case | Lookup | Outcome | Stored |\n|---|---|---|---|\n'
        +''.join(f"| {r['case']} | {r['lookup_state']} | {r['cache_state']} | {r['stored']} |\n" for r in records)
        +'\nThe SQLite file is an inspectable state fixture, not evidence that the source page remains current.\n')
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    d=sub.add_parser('demo');d.add_argument('--out',required=True,type=Path)
    stats=sub.add_parser('inspect');stats.add_argument('--cache',required=True,type=Path)
    fetch=sub.add_parser('fetch');fetch.add_argument('--profile',required=True,type=Path);fetch.add_argument('--cache',required=True,type=Path)
    fetch.add_argument('--max-age',type=int,default=3600);fetch.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    try:
        if args.command=='demo':print(json.dumps(demo(args.out)));return 0
        if args.command=='inspect':
            if not args.cache.is_file():raise ValueError('cache database does not exist')
            with Cache(args.cache) as cache:print(json.dumps(cache.stats()))
            return 0
        profile=json.loads(args.profile.read_text(encoding='utf-8'));request_for(profile);valid_age(args.max_age)
        if args.out.exists():raise FileExistsError('output directory exists; choose a new one')
        def live_collector(current):
            from nstdata_ai_crawl import NstDataClient
            token=os.environ.get('NSTDATA_API_TOKEN')
            if not token:raise ValueError('cache miss: set NSTDATA_API_TOKEN for service collection')
            with NstDataClient(token,max_response_bytes=4*1024*1024) as client:return collect(current,client)
        with Cache(args.cache) as cache:result=resolve(profile,cache,args.max_age,live_collector)
        save_result(args.out,result);print(json.dumps({'cache_state':result['cache_state'],'stored':result['stored']}))
        return 0 if result['cache_state'] in {'hit','collected'} else 2
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as error:parser.exit(1,str(error)+'\n')


if __name__=='__main__':raise SystemExit(main())
