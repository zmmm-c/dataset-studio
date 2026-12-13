"""Local, frame-first LeRobot dataset curation. Source datasets are read-only."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import random
import re
import shutil
import threading
from pathlib import Path

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from PIL import Image

from grid_geometry import corners_from_nodes, nodes_from_corners, validate_nodes
from mesh_geometry import legacy_mesh, make_mesh, validate_mesh, workspace_for_mesh, validate_workspace_mesh

NAMES = ['左上', '中上', '右上', '左中', '中心', '右中', '左下', '中下', '右下']
DEFAULT_CORNERS = [[.12, .15], [.88, .15], [.88, .85], [.12, .85]]


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    tmp.replace(path)


def safe_child(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('数据集内的文件路径越界')
    return path


def validate_corners(corners):
    pts = np.asarray(corners, dtype=float)
    if pts.shape != (4, 2) or not np.isfinite(pts).all() or (pts < 0).any() or (pts > 1).any():
        raise ValueError('四个角点必须在图像范围内')
    edges = np.roll(pts, -1, axis=0) - pts
    cross = edges[:, 0] * np.roll(edges, -1, axis=0)[:, 1] - edges[:, 1] * np.roll(edges, -1, axis=0)[:, 0]
    area = .5 * abs(np.dot(pts[:, 0], np.roll(pts[:, 1], -1)) - np.dot(pts[:, 1], np.roll(pts[:, 0], -1)))
    if not (cross > 0).all() or area < .015:
        raise ValueError('边界须按左上、右上、右下、左下排列，不能交叉或过小')
    return pts.tolist()


class Dataset:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.info = json.loads((self.root / 'meta/info.json').read_text(encoding='utf-8'))
        self.version = self.info.get('codebase_version', '')
        if not (self.version.startswith('v3.') or self.version.startswith('v2.')):
            raise ValueError(f'暂支持 LeRobot v2.x / v3.x，当前为 {self.version}')
        self.id = hashlib.sha256(str(self.root).lower().encode()).hexdigest()[:16]
        self.cameras = [k for k, f in self.info['features'].items() if f['dtype'] in ('video', 'image')]
        self.cameras.sort(key=lambda k: (k != 'observation.images.top', 'top' not in k, k))
        self.tables = {}
        self.lock = threading.RLock()
        if self.version.startswith('v3'):
            rows = [r for p in sorted((self.root / 'meta/episodes').rglob('*.parquet')) for r in pq.read_table(p).to_pylist()]
        else:
            rows = [json.loads(s) for s in (self.root / 'meta/episodes.jsonl').read_text(encoding='utf-8').splitlines() if s.strip()]
            stats_file = self.root / 'meta/episodes_stats.jsonl'
            if stats_file.exists():
                stats = {r['episode_index']: r['stats'] for r in map(json.loads, stats_file.read_text(encoding='utf-8').splitlines()) if r}
                for r in rows:
                    for key, values in stats.get(r['episode_index'], {}).items():
                        for stat, value in values.items():
                            r[f'stats/{key}/{stat}'] = value
        self.episodes = {int(r['episode_index']): r for r in rows}
        if len(self.episodes) != self.info['total_episodes']:
            raise ValueError('meta/info.json 中轨迹数量与实际元数据不一致')
        if not self.cameras or not self.episodes:
            raise ValueError('数据集没有相机或轨迹')
        fingerprint = f"{self.root}|{(self.root/'meta/info.json').stat().st_mtime_ns}|{self.info['total_frames']}"
        self.fingerprint = hashlib.sha256(fingerprint.encode()).hexdigest()[:20]

    def file(self, ep, kind, camera=None):
        row = self.episodes[ep]
        args = {'episode_index': ep, 'episode_chunk': ep // self.info.get('chunks_size', 1000), 'video_key': camera}
        prefix = 'data' if kind == 'data' else f'videos/{camera}'
        args.update(chunk_index=row.get(prefix + '/chunk_index', 0), file_index=row.get(prefix + '/file_index', 0))
        return safe_child(self.root, self.info[kind + '_path'].format(**args))

    def table(self, ep):
        path = self.file(ep, 'data')
        with self.lock:
            if path not in self.tables:
                self.tables[path] = pq.read_table(path)
            t = self.tables[path]
        return t.filter(pa.compute.equal(t['episode_index'], ep)).sort_by('frame_index')

    def video_start(self, ep, camera):
        return float(self.episodes[ep].get(f'videos/{camera}/from_timestamp', 0))

    def first_image(self, ep, camera):
        if ep not in self.episodes or camera not in self.cameras:
            raise ValueError('轨迹或相机不存在')
        if self.info['features'][camera]['dtype'] == 'image':
            value = self.table(ep)[camera][0].as_py()
            if isinstance(value, dict):
                image = Image.open(io.BytesIO(value['bytes'])) if value.get('bytes') else Image.open(safe_child(self.root, value['path']))
            else:
                image = Image.fromarray(np.asarray(value, dtype=np.uint8))
            return image.convert('RGB'), 0.0
        target = self.video_start(ep, camera)
        # First data timestamp can be nonzero in externally produced datasets.
        target += float(self.table(ep)['timestamp'][0].as_py())
        best, distance, actual = None, float('inf'), None
        with av.open(str(self.file(ep, 'video', camera)), mode='r') as container:
            stream = container.streams.video[0]
            stream.thread_type = 'AUTO'
            container.seek(max(0, int(target / stream.time_base) - 1), stream=stream, backward=True)
            for frame in container.decode(stream):
                if frame.pts is None:
                    continue
                ts = float(frame.pts * stream.time_base)
                if abs(ts - target) < distance:
                    best, distance, actual = frame, abs(ts - target), ts
                if ts >= target:
                    break
            if best is None or distance > max(.001, .51 / self.info['fps']):
                raise ValueError(f'首帧时间戳不匹配：目标 {target:.6f}s，最近帧 {actual}')
            return best.to_image().convert('RGB'), actual

    def summary(self):
        return {'id': self.id, 'name': self.root.name, 'root': str(self.root), 'version': self.version,
                'count': len(self.episodes), 'fps': self.info['fps'], 'cameras': self.cameras,
                'fingerprint': self.fingerprint}


class Studio:
    def __init__(self, runtime):
        self.runtime = Path(runtime)
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.datasets = {}
        self.lock = threading.RLock()

    def load(self, path):
        ds = Dataset(path)
        with self.lock:
            self.datasets[ds.id] = ds
        return ds

    def scan(self, path):
        base = Path(path).resolve()
        if not base.is_dir():
            raise ValueError('目录不存在')
        errors = []
        for p in sorted(base.rglob('meta/info.json')):
            if any(s.startswith('.') or '.partial-' in s for s in p.parts):
                continue
            try:
                self.load(p.parent.parent)
            except Exception as e:
                errors.append({'path': str(p.parent.parent), 'error': str(e)})
        return errors

    def state(self, ds):
        path = self.runtime / 'annotations' / (ds.id + '.json')
        if path.exists():
            s = json.loads(path.read_text(encoding='utf-8'))
            if s['fingerprint'] != ds.fingerprint:
                raise ValueError('数据集内容已变更，旧标注已保留。请先备份并移开此数据集的标注文件再加载')
            if 'nodes' not in s:
                s['nodes'] = nodes_from_corners(s['corners'])
            s.setdefault('mesh',legacy_mesh(s['nodes']))
            s.setdefault('workspace',workspace_for_mesh(s['mesh']))
            s.setdefault('quotas',[10]*len(s['mesh']['cells']))
            s['layout_version']=4 if s.get('layout_version')==4 else 2
            s.setdefault('outlines',{})
            return s
        return {'fingerprint': ds.fingerprint, 'root': str(ds.root), 'revision': 0, 'camera': ds.cameras[0],
                'corners': copy.deepcopy(DEFAULT_CORNERS), 'nodes': nodes_from_corners(DEFAULT_CORNERS),
                'mesh':legacy_mesh(nodes_from_corners(DEFAULT_CORNERS)), 'workspace':copy.deepcopy(DEFAULT_CORNERS),
                'quotas':[10]*9, 'layout_version':2, 'outlines':{},
                'calibrated': False, 'names': NAMES[:], 'labels': {}}

    def save(self, ds, state):
        dump(self.runtime / 'annotations' / (ds.id + '.json'), state)

    def label(self, ds, ep, region, revision=None, base_revision=None):
        if ep not in ds.episodes or (region is not None and (type(region) is not int or region < -2)):
            raise ValueError('无效轨迹或区域')
        with self.lock:
            state = self.state(ds)
            if base_revision is not None and base_revision!=state['revision']:
                raise ValueError('区域已在另一页面改变，请刷新后重新确认分类')
            if region is not None and region>=len(state['mesh']['cells']) and (revision is None or revision==state['revision']):
                raise ValueError('无效区域')
            if not state['calibrated']:
                raise ValueError('请先确认并保存区域布局')
            revision = state['revision'] if revision is None else revision
            if type(revision) is not int or not 0 <= revision <= state['revision']:
                raise ValueError('标注版本无效')
            before = state['labels'].get(str(ep))
            if region is None:
                state['labels'].pop(str(ep), None)
            else:
                state['labels'][str(ep)] = {'region': region, 'revision': revision}
            self.save(ds, state)
        return state, before

    def layout(self, ds, body):
        if 'mesh' in body:
            mesh=validate_mesh(body['mesh'])
            workspace=validate_corners(body['workspace'])
            camera,names=body['camera'],body['names']
            n=len(mesh['cells'])
            quotas=self.validate_quotas(body['quotas'],n)
            if camera not in ds.cameras or len(names)!=n or any(not isinstance(v,str) or not v.strip() or len(v)>20 for v in names):
                raise ValueError('区域名称或相机无效')
            with self.lock:
                state=self.state(ds)
                if body.get('base_revision',state['revision'])!=state['revision']:
                    raise ValueError('布局已在另一页面改变，请刷新后重试')
                same=(mesh['cells']==state['mesh']['cells'] and np.shape(mesh['vertices'])==np.shape(state['mesh']['vertices'])
                      and np.allclose(mesh['vertices'],state['mesh']['vertices'],rtol=0,atol=1e-12))
                # Preserve a legacy, locally edited grid unchanged. New layouts must tile their workspace.
                legacy_edit=(state['layout_version']<4 and body.get('layout_version')==2 and mesh['cells']==state['mesh']['cells'])
                if (not same or state['layout_version']==4) and not legacy_edit:validate_workspace_mesh(mesh,workspace)
                if not same or camera!=state['camera']:state['revision']+=1
                version=state['layout_version'] if same or legacy_edit else 4
                state.update(mesh=mesh,workspace=workspace,quotas=quotas,names=names,camera=camera,calibrated=True,layout_version=version)
                self.save(ds,state)
                return state
        nodes = validate_nodes(body['nodes'] if 'nodes' in body else nodes_from_corners(validate_corners(body['corners'])))
        corners = corners_from_nodes(nodes)
        camera = body['camera']
        names = body['names']
        if camera not in ds.cameras or len(names) != 9 or any(not isinstance(n, str) or not n.strip() or len(n) > 20 for n in names):
            raise ValueError('相机或区域名称无效')
        with self.lock:
            state = self.state(ds)
            if state['mesh']!=legacy_mesh(state['nodes']):
                raise ValueError('当前布局已使用自由分区，请刷新旧页面后再保存')
            if 'nodes' not in body and not np.allclose(state['nodes'], nodes_from_corners(state['corners']), rtol=0, atol=1e-12):
                raise ValueError('当前布局包含独立节点，请刷新页面后再保存，避免丢失已调整的网格')
            changed = not np.allclose(nodes, state['nodes'], rtol=0, atol=1e-12) or camera != state['camera']
            if changed:
                state['revision'] += 1
            state.update(corners=corners, nodes=nodes, camera=camera, names=names, calibrated=True)
            state.update(mesh=legacy_mesh(nodes),workspace=workspace_for_mesh(legacy_mesh(nodes)))
            self.save(ds, state)
            return state

    def preview(self, ds, seed):
        state = self.state(ds)
        if not state['calibrated']:
            raise ValueError('请先保存网格边界')
        rng = random.Random(int(seed))
        regions, chosen = [], []
        for region,quota in enumerate(state['quotas']):
            candidates = sorted(int(ep) for ep, label in state['labels'].items()
                                if label['region'] == region and label['revision'] == state['revision'])
            picks = sorted(rng.sample(candidates, min(quota, len(candidates))))
            regions.append({'region': region, 'name': state['names'][region], 'target':quota,'available': len(candidates), 'episodes': picks})
            chosen += picks
        # Preserve episode integrity; randomize dataset episode order as well.
        rng.shuffle(chosen)
        return {'seed': int(seed), 'source': str(ds.root), 'fingerprint': ds.fingerprint, 'regions': regions,
                'episodes': chosen, 'total': len(chosen), 'target':sum(state['quotas']),
                'layout': {k: state[k] for k in ('corners', 'nodes', 'mesh','workspace','quotas','names', 'camera', 'revision')}}

    @staticmethod
    def validate_quotas(quotas,count):
        if not isinstance(quotas,list) or len(quotas)!=count or any(type(n) is not int or not 0<=n<=100000 for n in quotas):
            raise ValueError('每区配额须为 0–100000 的整数，0 表示不抽取该区')
        return quotas

    def sampling(self,ds,quotas,revision):
        with self.lock:
            state=self.state(ds)
            if revision!=state['revision']:raise ValueError('区域已改变，请刷新页面')
            state['quotas']=self.validate_quotas(quotas,len(state['mesh']['cells']))
            self.save(ds,state)
            return state

    def reset_labels(self,ds):
        import uuid
        with self.lock:
            state=self.state(ds)
            backup=self.runtime/'backups'/f'{ds.id}-labels-{uuid.uuid4().hex[:10]}.json'
            dump(backup,state)
            state['labels']={}
            self.save(ds,state)
            return state,str(backup.resolve())

    def outline(self,ds,ep,camera,polygon):
        from vision import validate_polygon
        if ep not in ds.episodes or camera not in ds.cameras:raise ValueError('轨迹或相机无效')
        polygon=validate_polygon(polygon) if polygon is not None else None
        with self.lock:
            state=self.state(ds);key=f'{camera}:{ep}'
            if polygon is None:state['outlines'].pop(key,None)
            else:state['outlines'][key]=polygon
            self.save(ds,state)
        return polygon


def numeric_stats(values):
    a = np.asarray(values)
    if a.ndim == 1:
        a = a[:, None]
    if not np.isfinite(a).all():
        raise ValueError('所选轨迹包含 NaN/Inf，无法导出用于训练的统计量')
    stats = {k: f(a, axis=0).tolist() for k, f in [('min', np.min), ('max', np.max), ('mean', np.mean), ('std', np.std)]}
    stats['count'] = [len(a)]
    for q in [1, 10, 50, 90, 99]:
        stats[f'q{q:02d}'] = np.quantile(a, q / 100, axis=0).tolist()
    return stats


def aggregate_image_stats(stats):
    weights = np.array([s['count'][0] for s in stats], dtype=float)
    weights /= weights.sum()
    means = np.array([s['mean'] for s in stats])
    w = weights.reshape((-1,) + (1,) * (means.ndim - 1))
    mean = (w * means).sum(axis=0)
    std = np.sqrt(np.maximum(0, (w * (np.array([s['std'] for s in stats]) ** 2 + means ** 2)).sum(axis=0) - mean ** 2))
    return {'mean': mean.tolist(), 'std': std.tolist(), 'min': np.min([s['min'] for s in stats], axis=0).tolist(),
            'max': np.max([s['max'] for s in stats], axis=0).tolist(), 'count': [sum(s['count'][0] for s in stats)]}


def export_dataset(ds, plan, parent, name, progress=lambda *args: None):
    """Write a standalone v3 dataset. Copy referenced media losslessly, retain original offsets."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', name) or name.endswith('.') or name.upper().split('.')[0] in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
        raise ValueError('名称请使用字母、数字、下划线或短横线（不能使用 Windows 保留名）')
    parent = Path(parent).expanduser().resolve()
    dest = parent / name
    if not parent.is_dir():
        raise ValueError('保存父目录不存在，请先创建或选择已有目录')
    if dest.exists() or dest.is_relative_to(ds.root):
        raise ValueError('目标已存在或位于源数据集内部，请改用新的输出目录')
    chosen = plan['episodes']
    if not chosen or len(chosen) != len(set(chosen)) or any(e not in ds.episodes for e in chosen):
        raise ValueError('没有可导出的轨迹或抽样清单无效')
    import uuid
    staging = parent / ('.' + name + '.partial-' + uuid.uuid4().hex[:8])
    staging.mkdir()
    try:
        tables, rows, media, all_numeric = [], [], {}, {}
        offset = 0
        camera_stats = {k: [] for k in ds.cameras}
        for new_ep, old_ep in enumerate(chosen):
            t = ds.table(old_ep)
            n = len(t)
            if n != ds.episodes[old_ep]['length'] or t['frame_index'].to_pylist() != list(range(n)):
                raise ValueError(f'轨迹 {old_ep} 长度或帧序号异常')
            for key, values in [('episode_index', [new_ep] * n), ('index', list(range(offset, offset+n)))]:
                idx = t.schema.get_field_index(key)
                t = t.set_column(idx, t.schema.field(idx), pa.array(values, type=t.schema.field(idx).type))
            row = {'episode_index': new_ep, 'tasks': ds.episodes[old_ep].get('tasks', []), 'length': n,
                   'data/chunk_index': 0, 'data/file_index': 0, 'dataset_from_index': offset, 'dataset_to_index': offset+n,
                   'meta/episodes/chunk_index': 0, 'meta/episodes/file_index': 0}
            for key, feat in ds.info['features'].items():
                if feat['dtype'] == 'video':
                    src = ds.file(old_ep, 'video', key)
                    if src not in media:
                        target = Path('videos') / key / 'chunk-000' / f'file-{len(media):03d}.mp4'
                        media[src] = target
                    fi = int(media[src].stem.split('-')[1])
                    start = ds.video_start(old_ep, key)
                    row.update({f'videos/{key}/chunk_index': 0, f'videos/{key}/file_index': fi,
                                f'videos/{key}/from_timestamp': start, f'videos/{key}/to_timestamp': start+n/ds.info['fps']})
                elif feat['dtype'] == 'image':
                    # Embed external image references so exports never depend on the source folder.
                    vals = t[key].to_pylist()
                    for val in vals:
                        if isinstance(val, dict) and not val.get('bytes') and val.get('path'):
                            val['bytes'] = safe_child(ds.root, val['path']).read_bytes()
                            val['path'] = None
                    idx = t.schema.get_field_index(key)
                    t = t.set_column(idx, t.schema.field(idx), pa.array(vals, type=t.schema.field(idx).type))
                if key in ds.cameras:
                    stats = {k.rsplit('/', 1)[1]: v for k, v in ds.episodes[old_ep].items() if k.startswith(f'stats/{key}/')}
                    if not all(s in stats for s in ('mean', 'std', 'min', 'max', 'count')):
                        raise ValueError(f'轨迹 {old_ep} 缺少 {key} 的统计量；请先用 LeRobot 补全统计量')
                    camera_stats[key].append(stats)
                elif key in t.column_names and feat['dtype'] not in ('string', 'list', 'dict'):
                    stats = numeric_stats(t[key].to_pylist())
                    all_numeric.setdefault(key, []).extend(t[key].to_pylist())
                else:
                    continue
                for s, v in stats.items():
                    row[f'stats/{key}/{s}'] = v
            tables.append(t)
            rows.append(row)
            offset += n
            progress(5 + 35*(new_ep+1)/len(chosen), f'整理轨迹 {new_ep+1}/{len(chosen)}')
        table = pa.concat_tables(tables)
        out_data = staging / 'data/chunk-000/file-000.parquet'
        out_data.parent.mkdir(parents=True)
        pq.write_table(table, out_data)
        for i, (src, rel) in enumerate(media.items()):
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            progress(40+45*(i+1)/max(1,len(media)), f'复制原始视频 {i+1}/{len(media)}')
        out_meta = staging / 'meta/episodes/chunk-000/file-000.parquet'
        out_meta.parent.mkdir(parents=True)
        pq.write_table(pa.Table.from_pylist(rows), out_meta)
        task_file = ds.root / 'meta/tasks.parquet'
        if task_file.exists():
            shutil.copyfile(task_file, staging/'meta/tasks.parquet')
        else:
            import pandas as pd
            tasks = [json.loads(s) for s in (ds.root/'meta/tasks.jsonl').read_text(encoding='utf-8').splitlines() if s.strip()]
            pd.DataFrame({'task_index': [t['task_index'] for t in tasks]}, index=[t['task'] for t in tasks]).to_parquet(staging/'meta/tasks.parquet')
        stats = {k: numeric_stats(v) for k,v in all_numeric.items()}
        stats.update({k: aggregate_image_stats(v) for k,v in camera_stats.items()})
        dump(staging/'meta/stats.json', stats)
        info = copy.deepcopy(ds.info)
        info.update(codebase_version='v3.0', total_episodes=len(chosen), total_frames=offset,
                    chunks_size=1000, data_files_size_in_mb=100, video_files_size_in_mb=200,
                    data_path='data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet',
                    video_path='videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4',
                    splits={'train': f'0:{len(chosen)}'})
        for key in ('total_chunks','total_videos'):
            info.pop(key, None)
        dump(staging/'meta/info.json', info)
        manifest = copy.deepcopy(plan)
        manifest['mapping'] = [{'source_episode': old, 'episode_index': i} for i,old in enumerate(chosen)]
        manifest['media_mode'] = 'lossless_copy_referenced_files_original_timestamps'
        dump(staging/'selection_manifest.json', manifest)
        check = Dataset(staging)
        if len(check.episodes) != len(chosen) or table['index'].to_pylist() != list(range(offset)):
            raise ValueError('导出校验未通过')
        if dest.exists():
            raise ValueError('输出目录在导出过程中被占用')
        staging.rename(dest)
        progress(100, '导出完成')
        return {'path': str(dest), 'episodes': len(chosen), 'frames': offset, 'video_files': len(media)}
    except Exception:
        # The partial folder is retained for diagnosis; no user data is deleted.
        progress(0, f'导出失败，临时文件保留在 {staging}')
        raise
