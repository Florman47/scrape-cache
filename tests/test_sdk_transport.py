from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from nstdata_ai_crawl import NstDataClient
from cache import Cache, collect, resolve
from test_cache import profile


class SDKTransportTests(unittest.TestCase):
    def run_case(self,mode):
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                seen.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length']))),self.headers.get('x-api-key')))
                if mode=='http_error':self.send_response(503);self.end_headers();return
                data={'metadata':{'statusCode':404 if mode=='target_404' else 200},'truncated':None if mode=='unknown' else False}
                if mode=='inline':data['markdown']='# Original inline cache fixture\n'
                else:data['markdownRef']='fictional-cache-markdown'
                payload={'code':200,'err':False,'data':{'status':'completed','success':True,'id':'fictional-task','data':data}}
                self.send_response(200);self.end_headers();self.wfile.write(json.dumps(payload).encode())
            def do_GET(self):
                seen.append((self.path,None,self.headers.get('x-api-key')))
                self.send_response(200);self.end_headers();self.wfile.write(b'# Original reference fixture\n')
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with tempfile.TemporaryDirectory() as directory, NstDataClient('fictional-test-token',base_url=f'http://127.0.0.1:{server.server_port}') as client:
                    with Cache(Path(directory)/'cache.sqlite') as cache:
                        result=resolve(profile(),cache,60,lambda p:collect(p,client),lambda:1000)
                        if result['stored']:
                            again=resolve(profile(),cache,60,lambda p:self.fail('must use local cache'),lambda:1010)
                            self.assertEqual(again['cache_state'],'hit')
                        return result,seen
            finally:server.shutdown();thread.join()

    def test_reference_download_then_cache_hit(self):
        result,seen=self.run_case('reference')
        self.assertTrue(result['stored'])
        self.assertEqual(seen[0][0],'/api/v1/crawl/scrape')
        self.assertEqual(seen[0][1]['formats'],['markdown'])
        self.assertIn('st=fictional-cache-markdown',seen[1][0])
        self.assertTrue(all(x[2]=='fictional-test-token' for x in seen))

    def test_inline_body_is_stored_without_reference_request(self):
        result,seen=self.run_case('inline')
        self.assertTrue(result['stored']);self.assertEqual(len(seen),1)

    def test_unknown_flag_does_not_read_or_store_content(self):
        result,seen=self.run_case('unknown')
        self.assertFalse(result['stored']);self.assertEqual(len(seen),1)

    def test_target_404_not_cached(self):
        result,seen=self.run_case('target_404')
        self.assertEqual(result['cache_state'],'not_cached');self.assertEqual(len(seen),1)

    def test_api_error_not_cached(self):
        result,_=self.run_case('http_error')
        self.assertEqual(result['observation']['error_kind'],'http');self.assertFalse(result['stored'])


if __name__=='__main__':unittest.main()
