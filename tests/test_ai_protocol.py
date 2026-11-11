import io
import json
import unittest
from unittest.mock import patch
import urllib.request
import ai_assistant as ai

class ModelProtocolTests(unittest.TestCase):
    def response(self, content, finish='stop'):
        return json.dumps({'choices':[{'finish_reason':finish,'message':{'content':content}}]}).encode()

    def run_response(self, raw):
        with patch('ai_assistant._post_model',return_value=raw):
            return ai.classify('当前状态')

    def test_valid_enum(self):
        for intent in ai.INTENTS:
            self.assertEqual(self.run_response(self.response(json.dumps({'intent':intent}))),intent)

    def test_invalid_responses_fail_closed(self):
        for raw in [b'bad',b'{}',b'{"choices":["oops"]}',b'['*1100+b']'*1100,b'x'*16385,self.response('{"intent":"execute"}'),self.response('{"intent":"status","command":"move"}'),self.response('```json\n{"intent":"status"}\n```'),self.response('{"intent":"status"}','length'),self.response('{"intent":null}')]:
            with self.subTest(raw=raw[:80]),self.assertRaises(ai.InvalidModelResult): self.run_response(raw)

    def test_local_only_no_proxy_and_no_redirect(self):
        captured={}
        class FakeSocket:
            def settimeout(self,value): pass
            def dup(self): return self
            def shutdown(self,how): pass
            def close(self): pass
        class Connection:
            def __init__(inner,host,port,timeout):
                captured.update(host=host,port=port,timeout=timeout)
                inner.sock=FakeSocket()
            def connect(inner): pass
            def request(inner,method,path,body,headers):
                captured.update(method=method,path=path,payload=json.loads(body))
            def getresponse(inner):
                result=io.BytesIO(self.response('{"intent":"status"}'));result.status=captured.get('status',200)
                return result
            def close(inner): pass
        with patch('ai_assistant.http.client.HTTPConnection',Connection): ai.classify('设备怎样')
        self.assertEqual((captured['host'],captured['port']),('127.0.0.1',18081))
        self.assertEqual(captured['path'],'/v1/chat/completions')
        self.assertLessEqual(captured['timeout'],30)
        payload=captured['payload']
        self.assertEqual(payload['model'],'local-qwen3-1.7b')
        self.assertFalse(payload['chat_template_kwargs']['enable_thinking'])
        self.assertEqual(payload['response_format']['json_schema']['schema'],ai.INTENT_SCHEMA)
        messages=payload['messages']
        self.assertEqual(len(messages),16)
        self.assertEqual(messages[0]['role'],'system')
        self.assertEqual(messages[-1],{'role':'user','content':'设备怎样'})
        self.assertEqual([m['role'] for m in messages[1:-1]],['user','assistant']*7)
        self.assertEqual({json.loads(m['content'])['intent'] for m in messages if m['role']=='assistant'},set(ai.INTENTS))
        self.assertTrue(all(m['content'] for m in messages))
        captured['status']=302
        with patch('ai_assistant.http.client.HTTPConnection',Connection),self.assertRaises(OSError):
            ai.classify('当前状态')


class ModelDeadlineTests(unittest.TestCase):
    def test_slow_dribble_has_total_deadline(self):
        import http.client
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        import time
        body=json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'{"intent":"status"}'}}]}).encode()
        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(inner):
                inner.rfile.read(int(inner.headers['Content-Length']))
                inner.send_response(200);inner.send_header('Content-Length',str(len(body)));inner.end_headers()
                try:
                    for byte in body:
                        inner.wfile.write(bytes([byte]));inner.wfile.flush();time.sleep(.02)
                except OSError: pass
            def log_message(self,*args): pass
        srv=ThreadingHTTPServer(('127.0.0.1',0),SlowHandler)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        # This redirects ONLY the test transport to a real slow loopback fixture.
        original_connection=http.client.HTTPConnection
        def fixture_connection(host,port,timeout):
            return original_connection('127.0.0.1',srv.server_port,timeout=timeout)
        started=time.monotonic()
        with patch('ai_assistant.http.client.HTTPConnection',side_effect=fixture_connection),patch.object(ai,'TIMEOUT',.1):
            try: ai.classify('当前状态')
            except (OSError,ai.InvalidModelResult): pass
        self.assertLess(time.monotonic()-started,.8,'socket inactivity timeout is not a total inference deadline')
