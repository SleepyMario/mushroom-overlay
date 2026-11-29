import os,sys,json,time,socket,subprocess,tempfile,threading
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from kylin_client import desktop
seen=[]
class Backend(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):
  if self.path=='/kylin/bridge.js':body=b'/* KylinSync /kylin/api/sync */'
  else:
   seen.append(parse_qs(urlsplit(self.path).query).get('q',[''])[0])
   body=b'<!doctype html><title>Isolated Qylyn handoff test</title><p>Local test. No real model or archive.</p>'
  self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
with tempfile.TemporaryDirectory(prefix='qylyn-bar-gui-') as temp:
 root=Path(temp);os.environ['XDG_RUNTIME_DIR']=str(root/'run');(root/'run').mkdir(mode=0o700)
 server=ThreadingHTTPServer(('127.0.0.1',0),Backend);threading.Thread(target=server.serve_forever,daemon=True).start()
 cfg=root/'config.json';cfg.write_text(json.dumps({'service_url':f'http://127.0.0.1:{server.server_port}'}))
 read_fd,write_fd=os.pipe()
 xvfb=subprocess.Popen(['Xvfb','-displayfd',str(write_fd),'-screen','0','1280x900x24','-nolisten','tcp'],pass_fds=(write_fd,),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 os.close(write_fd)
 with os.fdopen(read_fd) as handle:display=handle.readline().strip()
 os.environ['GTK_USE_PORTAL']='0';os.environ['GIO_USE_VFS']='local';os.environ['XDG_CURRENT_DESKTOP']='';os.environ['GTK_MODULES']='';os.environ['DISPLAY']=':'+display;os.environ['GDK_BACKEND']='x11';os.environ['LIBGL_ALWAYS_SOFTWARE']='1'
 proc=subprocess.Popen([sys.executable,'-m','kylin_client.desktop','--serve',str(cfg)],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
 try:
  address=desktop.runtime_directory(cfg)/'app.sock'
  for _ in range(100):
   if address.exists():break
   if proc.poll() is not None:raise RuntimeError('App failed to start')
   time.sleep(.1)
  questions=['桌面問題 & café 🐉','second question? x=1 # safe']
  for question in questions:desktop.launch(question,cfg)
  for _ in range(100):
   if all(q in seen for q in questions):break
   time.sleep(.1)
  assert all(seen.count(q)==1 for q in questions),seen
  assert proc.poll() is None,'App did not survive repeated requests'
  print('PASS: two native WebKit app windows opened, exact Unicode questions each reached the isolated backend once; same app process survived.')
 finally:
  proc.terminate();proc.wait(timeout=10)
  err=proc.stderr.read().decode()
  if err:print(err[-1500:])
  xvfb.terminate();xvfb.wait(timeout=10);server.shutdown();server.server_close()
