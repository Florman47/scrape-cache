from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from cache import Cache, acceptable, identity, request_for, resolve, iso, save_result


def profile(**changes):
    value=dict(namespace='fictional-public',url='https://example.test/guide',format='markdown',options={'onlyMainContent':True})
    value.update(changes);return value


def observation(p=None, **changes):
    p=p or profile()
    value=dict(source_url=p['url'],format=p['format'],captured_at=iso(1000),status='completed',success=True,http_status=200,truncated=False,body='Original fictional guide.\n')
    value.update(changes);return value


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.path=Path(self.temporary.name)/'cache.sqlite';self.cache=Cache(self.path)
    def tearDown(self):self.cache.close();self.temporary.cleanup()

    def test_same_request_dictionary_order_same_key(self):
        p=profile();other=dict(reversed(list(p.items())))
        self.assertEqual(identity(p),identity(other))

    def test_changed_extraction_settings_separate(self):
        self.assertNotEqual(identity(profile())[0],identity(profile(options={'onlyMainContent':False}))[0])

    def test_default_and_explicit_default_use_same_request(self):
        self.assertEqual(identity(profile(options={})),identity(profile()))

    def test_namespace_separate(self):
        self.cache.put(profile(),observation(),60,1000)
        self.assertEqual(self.cache.get(profile(namespace='another-public'),60,1010)['state'],'miss')

    def test_format_separate(self):
        self.assertNotEqual(identity(profile())[0],identity(profile(format='html'))[0])

    def test_custom_cookies_not_silently_ignored(self):
        with self.assertRaisesRegex(ValueError,'headers/cookies'):request_for(profile(options={'cookies':[]}))

    def test_only_main_boolean_is_strict(self):
        with self.assertRaises(ValueError):request_for(profile(options={'onlyMainContent':'false'}))

    def test_embedded_credentials_rejected(self):
        with self.assertRaises(ValueError):request_for(profile(url='https://user:password@example.test/'))

    def test_fresh_hit_preserves_original_observation_time(self):
        self.cache.put(profile(),observation(),60,1000)
        result=resolve(profile(),self.cache,60,lambda p:self.fail('hit must not invoke collector'),lambda:1030)
        self.assertEqual(result['cache_state'],'hit')
        self.assertEqual(result['observation']['captured_at'],iso(1000))
        self.assertEqual(result['served_at'],iso(1030))

    def test_expiry_boundary_is_not_a_hit(self):
        self.cache.put(profile(),observation(),60,1000)
        self.assertEqual(self.cache.get(profile(),60,1060)['state'],'expired')

    def test_shorter_caller_window_applies(self):
        self.cache.put(profile(),observation(),60,1000)
        self.assertEqual(self.cache.get(profile(),10,1011)['state'],'expired')

    def test_longer_caller_window_cannot_extend_stored_ttl(self):
        self.cache.put(profile(),observation(),10,1000)
        self.assertEqual(self.cache.get(profile(),60,1011)['state'],'expired')

    def test_backwards_clock_blocks_collection(self):
        self.cache.put(profile(),observation(),60,1000)
        result=resolve(profile(),self.cache,60,lambda p:self.fail('clock anomaly must not collect'),lambda:999)
        self.assertEqual(result['cache_state'],'blocked_clock')

    def test_invalid_clock_rejected(self):
        with self.assertRaises(ValueError):self.cache.get(profile(),60,float('nan'))

    def test_boolean_ttl_rejected(self):
        with self.assertRaises(ValueError):self.cache.get(profile(),True,1000)

    def test_unknown_truncation_not_stored(self):
        self.assertFalse(self.cache.put(profile(),observation(truncated=None),60,1000))
        self.assertEqual(self.cache.stats()['entries'],0)

    def test_404_not_stored(self):
        self.assertFalse(self.cache.put(profile(),observation(http_status=404),60,1000))

    def test_other_source_not_stored_under_wrong_profile(self):
        self.assertFalse(self.cache.put(profile(),observation(source_url='https://example.test/other'),60,1000))

    def test_empty_content_not_stored(self):
        self.assertFalse(self.cache.put(profile(),observation(body=' \n'),60,1000))

    def test_body_change_in_database_detected(self):
        self.cache.put(profile(),observation(),60,1000)
        changed=observation(body='Changed without updating its recorded digest.')
        with self.cache.connection:self.cache.connection.execute('UPDATE entries SET observation_json=?',(json.dumps(changed),))
        self.assertEqual(self.cache.get(profile(),60,1010)['state'],'corrupt')

    def test_expired_failure_does_not_serve_stale_content(self):
        self.cache.put(profile(),observation(),60,1000)
        result=resolve(profile(),self.cache,60,lambda p:observation(status='failed',success=False,body=None),lambda:1070)
        self.assertEqual(result['cache_state'],'not_cached')
        self.assertIsNone(result['observation']['body'])

    def test_limited_cache_evicts_oldest(self):
        with Cache(Path(self.temporary.name)/'small.sqlite',max_entries=2) as cache:
            for index in range(3):
                p=profile(url=f'https://example.test/{index}');cache.put(p,observation(p),60,1000+index)
            self.assertEqual(cache.stats()['entries'],2)
            self.assertEqual(cache.get(profile(url='https://example.test/0'),60,1010)['state'],'miss')

    def test_existing_unrelated_database_is_not_modified(self):
        path=Path(self.temporary.name)/'unrelated.sqlite'
        with sqlite3.connect(path) as connection:connection.execute('CREATE TABLE original(value TEXT)')
        with self.assertRaises(ValueError):Cache(path)
        with sqlite3.connect(path) as connection:
            self.assertEqual(connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[('original',)])

    def test_extra_collector_secrets_not_persisted(self):
        value=observation();value['unrelated_private_field']='fictional marker'
        self.cache.put(profile(),value,60,1000)
        result=self.cache.get(profile(),60,1010)
        self.assertNotIn('unrelated_private_field',result['observation'])

    def test_existing_export_directory_preserved(self):
        out=Path(self.temporary.name)/'result';out.mkdir();(out/'keep.txt').write_text('original')
        with self.assertRaises(FileExistsError):save_result(out,{'cache_state':'hit','observation':None})
        self.assertEqual((out/'keep.txt').read_text(),'original')


if __name__=='__main__':unittest.main()
