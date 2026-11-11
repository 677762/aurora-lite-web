"""Experimental wrapper. Original server.py and write dispatch remain unchanged."""
import argparse
from datetime import datetime, timezone
import threading
from urllib.parse import urlsplit
import server
import ai_assistant as ai

ASSETS={'/':('ai.html','text/html'),'/index.html':('ai.html','text/html'),
        '/assistant.js':('assistant.js','text/javascript'),'/assistant.css':('assistant.css','text/css')}

class AIHandler(server._AuroraHandler):
    def _serve(self, *, head_only):
        path=urlsplit(self.path).path
        if path not in ASSETS:
            return super()._serve(head_only=head_only)
        self._response_started=False
        try:
            if self._reject_body(head_only=head_only): return
            name,mime=ASSETS[path]
            try:
                data=(server.STATIC_ROOT/name).read_bytes()
            except FileNotFoundError:
                return self._error(404,'资源不存在。',with_body=not head_only)
            self._response_started=True
            self.send_response(200)
            self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers()
            if not head_only: self.wfile.write(data)
        except Exception:
            self._server_error(head_only=head_only)

    def do_POST(self):
        if urlsplit(self.path).path!='/api/assistant': return super().do_POST()
        self._response_started=False
        try:
            origin=self.headers.get('Origin')
            expected=f'http://127.0.0.1:{self.server.server_port}'
            host=self.headers.get('Host')
            if (host!=f'127.0.0.1:{self.server.server_port}' or
                self.headers.get('X-Aurora-AI')!='readonly-v1' or
                self.headers.get('Content-Type','').split(';')[0].strip()!='application/json' or
                (origin is not None and origin!=expected)):
                return self._error(403,'只接受本机实验页面的 JSON 问答请求。',close=True)
            length=self._declared_length()
            if length is not None and length>4096:
                return self._error(413,'问题请求过长。',close=True)
            if self._reject_body(): return
            payload=self._json_object()
            if payload is None: return
            if (set(payload)!={'question'} or type(payload['question']) is not str or
                not 1<=len(payload['question'].strip())<=500):
                return self._error(400,'请输入 1–500 字的问题，且仅包含 question 字段。')
            if not self.server.inference_lock.acquire(blocking=False):
                return self._error(429,'本地模型正在处理上一问题，请稍后重试。')
            try:
                snapshot=self.server.snapshot() # world lock is released before inference
                stamp=datetime.now(timezone.utc).isoformat(timespec='seconds')
                question=payload['question'].strip()
                intent=ai.guard_intent(question)
                model_used=intent is None
                if model_used: intent=self.server.classifier(question)
                if intent not in ai.INTENTS: raise ai.InvalidModelResult('invalid intent')
                answer=ai.render_answer(intent,snapshot)
                current=self.server.snapshot()
                stale=(snapshot['control']!=current['control'] or snapshot['scene_id']!=current['scene_id'] or snapshot['patrol']['round_id']!=current['patrol']['round_id'])
                if stale: answer='注意：回答期间场景已变化，以下是提问时的旧快照，请重新提问核实。\n'+answer
                meta={'instance_id':snapshot['control']['instance_id'],'scene_id':snapshot['scene_id'],'round_id':snapshot['patrol']['round_id'],'revision':snapshot['control']['revision'],'timestamp':stamp}
                answer+=f"\n快照：场景 {meta['scene_id']} / 第 {meta['round_id']} 轮 / 修订 {meta['revision']} / {stamp}"
                self._send_json({'ok':True,'intent':intent,'model_used':model_used,'model':'Qwen3-1.7B' if model_used else None,'answer':answer,'snapshot':meta,'stale':stale})
            finally: self.server.inference_lock.release()
        except ai.InvalidModelResult:
            self._error(502,'本地模型返回无效分类，未生成事实答案。请换一种问法。')
        except (OSError,TimeoutError):
            self._error(503,'本地模型不可用或超时，未完成 AI 识别。请确认 127.0.0.1:18081 已启动。')
        except Exception:
            self._server_error()


def create_server(host='127.0.0.1',port=8004,world=None,classifier=None):
    if host!='127.0.0.1': raise ValueError('experimental AI server is loopback-only')
    httpd=server.AuroraServer((host,port),AIHandler,world if world is not None else server.World())
    httpd.classifier=classifier if classifier is not None else ai.classify
    httpd.inference_lock=threading.Lock()
    return httpd


def main():
    parser=argparse.ArgumentParser(description='AURORA local read-only AI experiment')
    parser.add_argument('--port',type=server._port_argument,default=8004)
    args=parser.parse_args()
    httpd=create_server(port=args.port)
    print(f'AI experiment: http://127.0.0.1:{args.port}/',flush=True)
    try: httpd.serve_forever()
    except KeyboardInterrupt: pass
    finally: httpd.server_close()

if __name__=='__main__': main()
