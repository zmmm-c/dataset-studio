"""Run: python server.py --root E:\\lerobot_datasets --port 8766"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import socket
import threading
import traceback
import uuid
import copy
from PIL import Image
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from core import Studio, dump, export_dataset
from grid_geometry import nodes_from_corners
from mesh_geometry import make_mesh, legacy_mesh, validate_mesh
from vision import detect_object, overlap_report, estimate_workspace, scene_workspace

HERE = Path(__file__).parent
# Initial boundaries inspected on each task's full top-camera first frame.
PRESETS = {
    'lab_circle_sorting_3views_merged': ('单孔 · 圆形', [[310,105],[490,115],[508,290],[310,290]]),
    'school_sorting_4plastic_3cam2holes_vertical_merged': ('双孔 · 长方形', [[300,100],[488,110],[498,282],[300,282]]),
    'lab_circle_sorting_3views_3holes': ('三孔 · 三角形', [[305,100],[488,110],[510,290],[305,286]]),
    'lab_circle_sorting_3views_camera_fixed': ('四孔 · 方形', [[290,85],[476,98],[495,278],[290,264]]),
    'five_hole_insertion_merged_2026-11-30': ('五孔 · 五边形', [[280,80],[457,90],[493,276],[280,286]]),
}


class App:
    def __init__(self, root, runtime):
        self.studio = Studio(runtime)
        self.root = str(root)
        self.errors = self.studio.scan(root)
        self.token = secrets.token_urlsafe(32)
        self.plans = {}
        self.jobs = {}
        self.export_lock = threading.Lock()
        self.frame_lock = threading.Lock()
        self.default_lock = threading.Lock()
        self.default_jobs = {}
        self.apply_presets()

    def apply_presets(self):
        for ds in self.studio.datasets.values():
            if not (self.studio.runtime/'annotations'/(ds.id+'.json')).exists():
                s = self.studio.state(ds)
                if ds.root.name in PRESETS:
                    s['corners'] = [[x/640,y/480] for x,y in PRESETS[ds.root.name][1]]
                else:
                    try:s['corners'],_=scene_workspace(ds.first_image(min(ds.episodes),s['camera'])[0])
                    except Exception:pass
                s['nodes'] = nodes_from_corners(s['corners'])
                s['mesh']=legacy_mesh(s['nodes']);s['workspace']=copy.deepcopy(s['corners']);s['layout_version']=2
                self.studio.save(ds,s)

    def defaults(self,ds,camera):
        if camera not in ds.cameras:raise ValueError('相机不存在')
        key=f'{ds.id}-{camera}'
        cache=self.studio.runtime/'defaults'/(hashlib.sha256(f'{ds.fingerprint}:{camera}:v3'.encode()).hexdigest()+'.json')
        with self.default_lock:
            if key not in self.default_jobs:
                if cache.exists():self.default_jobs[key]=json.loads(cache.read_text(encoding='utf-8'))
                else:
                    job={'status':'running','done':0,'total':len(ds.episodes)};self.default_jobs[key]=job
                    def work():
                        try:
                            first=Image.open(self.frame(ds,min(ds.episodes),camera)).convert('RGB')
                            if ds.root.name in PRESETS and camera=='observation.images.top':
                                seed=[[x/640,y/480] for x,y in PRESETS[ds.root.name][1]];method='按此任务胶带与机械臂边界预设'
                            else:seed,method=scene_workspace(first)
                            def frames():
                                for ep in sorted(ds.episodes):
                                    try:yield ep,Image.open(self.frame(ds,ep,camera)).convert('RGB')
                                    except Exception as e:yield ep,e
                            result=estimate_workspace(frames(),seed,progress=lambda done,ep:job.update(done=done))
                            job.update(status='done',result=result,seed_method=method,done=len(ds.episodes))
                            dump(cache,job)
                        except Exception as e:job.update(status='error',error=str(e))
                    threading.Thread(target=work,daemon=True).start()
            return copy.deepcopy(self.default_jobs[key])

    def catalog(self):
        out=[]
        for ds in self.studio.datasets.values():
            d=ds.summary()
            d['featured']=ds.root.name in PRESETS
            d['title']=PRESETS.get(ds.root.name,(ds.root.name,None))[0]
            out.append(d)
        featured=list(PRESETS)
        return sorted(out,key=lambda d:(not d['featured'], featured.index(d['name']) if d['featured'] else 99, d['name']))

    def frame(self, ds, ep, cam):
        key=hashlib.sha256(f'{ds.fingerprint}|{ep}|{cam}'.encode()).hexdigest()
        path=self.studio.runtime/'frames'/(key+'.jpg')
        with self.frame_lock:
            if not path.exists():
                im,ts=ds.first_image(ep,cam)
                path.parent.mkdir(parents=True,exist_ok=True)
                im.save(path,quality=92)
        return path

    def run_export(self, job_id, ds, plan, parent, name):
        job=self.jobs[job_id]
        def progress(value, message):
            job.update(progress=round(value),message=message)
        try:
            result=export_dataset(ds,plan,parent,name,progress)
            job.update(status='done',result=result,progress=100)
        except Exception as e:
            traceback.print_exc()
            job.update(status='error',error=str(e))
        finally:
            dump(self.studio.runtime/'jobs'/(job_id+'.json'),job)
            self.export_lock.release()


def handler_for(app, allow_remote=False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            if args and ('/api/job' in str(args[0]) or '/api/frame' in str(args[0])):
                return
            super().log_message(fmt,*args)

        def send(self,status,data,content_type='application/json; charset=utf-8'):
            raw=json.dumps(data,ensure_ascii=False,allow_nan=False).encode() if content_type.startswith('application/json') else data
            self.send_response(status)
            self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store' if 'image/' not in content_type else 'private, max-age=86400')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            try:self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError):pass

        def do_GET(self):
            try:
                url=urlsplit(self.path); q=parse_qs(url.query)
                if not allow_remote and self.headers.get('Host','').split(':')[0] not in ('127.0.0.1','localhost'):
                    return self.send(403,{'error':'仅允许本机访问'})
                if url.path=='/api/bootstrap':
                    return self.send(200,{'app_name':'lerobot-dataset-studio','grid_version':4,'token':app.token,'root':app.root,'datasets':app.catalog(),'errors':app.errors})
                if url.path=='/api/dataset':
                    ds=app.studio.datasets[q['id'][0]]
                    return self.send(200,{'dataset':ds.summary(),'state':app.studio.state(ds),
                        'episodes':[{'id':e,'length':r['length'],'duration':round(r['length']/ds.info['fps'],2)} for e,r in sorted(ds.episodes.items())]})
                if url.path=='/api/frame':
                    ds=app.studio.datasets[q['id'][0]]
                    p=app.frame(ds,int(q['episode'][0]),q['camera'][0])
                    return self.send(200,p.read_bytes(),'image/jpeg')
                if url.path=='/api/job':
                    job_id=q['id'][0]
                    if job_id not in app.jobs:
                        if len(job_id)!=32 or any(c not in '0123456789abcdef' for c in job_id):
                            raise ValueError('无效导出任务')
                        saved=app.studio.runtime/'jobs'/(job_id+'.json')
                        if not saved.exists():raise ValueError('导出任务记录不存在，若服务曾中断请检查输出目录')
                        app.jobs[job_id]=json.loads(saved.read_text(encoding='utf-8'))
                    return self.send(200,app.jobs[job_id])
                if url.path=='/api/annotations':
                    ds=app.studio.datasets[q['id'][0]]
                    return self.send(200,app.studio.state(ds))
                if url.path=='/api/defaults':
                    return self.send(200,app.defaults(app.studio.datasets[q['id'][0]],q['camera'][0]))
                static={'/':'index-v3.html','/mesh.js':'mesh.js','/styles.css':'styles.css','/grid.css':'grid.css','/planning.js':'planning.js','/planning.css':'planning.css','/studio-v3.js':'studio-v3.js'}
                if url.path in static:
                    typ='text/html; charset=utf-8' if url.path=='/' else ('text/css; charset=utf-8' if url.path.endswith('.css') else 'text/javascript; charset=utf-8')
                    return self.send(200,(HERE/static[url.path]).read_bytes(),typ)
                self.send(404,{'error':'页面不存在'})
            except Exception as e:
                self.send(400,{'error':str(e)})

        def do_POST(self):
            try:
                if self.headers.get('X-Studio-Token')!=app.token:
                    return self.send(403,{'error':'请刷新网页后重试'})
                size=int(self.headers.get('Content-Length',0))
                if size>200000:raise ValueError('请求过大')
                b=json.loads(self.rfile.read(size))
                path=urlsplit(self.path).path
                if path=='/api/load':
                    p=Path(b['path'])
                    if (p/'meta/info.json').exists():app.studio.load(p)
                    else:app.errors=app.studio.scan(p)
                    app.apply_presets()
                    return self.send(200,{'datasets':app.catalog(),'errors':app.errors})
                ds=app.studio.datasets[b['id']]
                if path=='/api/sampling':return self.send(200,{'state':app.studio.sampling(ds,b['quotas'],b['revision'])})
                if path=='/api/reset-labels':
                    if b.get('confirm')!=ds.id:raise ValueError('请确认要清空的当前数据集')
                    state,backup=app.studio.reset_labels(ds)
                    return self.send(200,{'state':state,'backup':backup})
                if path=='/api/mesh':return self.send(200,{'mesh':make_mesh(b['workspace'],b['count'],b.get('odd_row',0))})
                if path=='/api/outline':
                    polygon=app.studio.outline(ds,int(b['episode']),b['camera'],b.get('polygon'))
                    return self.send(200,{'polygon':polygon})
                if path=='/api/analyze':
                    camera=b['camera'];ep=int(b['episode']);state=app.studio.state(ds)
                    im=Image.open(app.frame(ds,ep,camera)).convert('RGB')
                    polygon=b.get('polygon')
                    if polygon is None and not b.get('force'):polygon=state['outlines'].get(f'{camera}:{ep}')
                    result={'polygon':polygon,'method':'人工轮廓','quality':'人工确认轮廓'} if polygon else detect_object(im,b['workspace'],b.get('color','auto'),b.get('seed'))
                    if result.get('polygon'):result.update(overlap_report(result['polygon'],validate_mesh(b['mesh']),*im.size))
                    return self.send(200,result)
                if path=='/api/label':
                    state,before=app.studio.label(ds,int(b['episode']),b.get('region'),b.get('revision'),b.get('base_revision'))
                    return self.send(200,{'state':state,'before':before})
                if path=='/api/layout':return self.send(200,{'state':app.studio.layout(ds,b)})
                if path=='/api/preview':
                    plan=app.studio.preview(ds,b['seed']); plan_id=uuid.uuid4().hex
                    if len(app.plans)>100:app.plans.clear()
                    app.plans[plan_id]=(ds.id,plan)
                    return self.send(200,{'plan_id':plan_id,**plan})
                if path=='/api/export':
                    plan_ds,plan=app.plans[b['plan_id']]
                    if plan_ds!=ds.id:raise ValueError('抽样清单与当前数据集不一致')
                    current=app.studio.preview(ds,plan['seed'])
                    if current!=plan:raise ValueError('标注或网格已变更，请重新预览抽样结果')
                    if not app.export_lock.acquire(blocking=False):raise ValueError('已有导出任务，请等待完成')
                    job_id=uuid.uuid4().hex
                    app.jobs[job_id]={'id':job_id,'status':'running','progress':0,'message':'准备导出'}
                    threading.Thread(target=app.run_export,args=(job_id,ds,plan,b['parent'],b['name']),daemon=True).start()
                    return self.send(202,app.jobs[job_id])
                self.send(404,{'error':'接口不存在'})
            except Exception as e:self.send(400,{'error':str(e)})
    return Handler


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',default=r'E:\lerobot_datasets')
    p.add_argument('--port',type=int,default=8766)
    p.add_argument('--host',default='127.0.0.1',help='监听地址；0.0.0.0 允许局域网其它设备访问')
    p.add_argument('--runtime',default=str(HERE/'.runtime'))
    args=p.parse_args()
    app=App(args.root,args.runtime)
    remote=args.host not in ('127.0.0.1','localhost')
    server=LocalServer((args.host,args.port),handler_for(app,allow_remote=remote))
    shown='127.0.0.1' if args.host=='0.0.0.0' else args.host
    print(f'Dataset Studio: http://{shown}:{args.port} | {len(app.studio.datasets)} datasets',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:server.server_close()


if __name__=='__main__':main()
