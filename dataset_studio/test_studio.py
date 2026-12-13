import json
from pathlib import Path

import av
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from core import Dataset, Studio, dump, export_dataset, validate_corners
from grid_geometry import corners_from_nodes, grid_cells, nodes_from_corners, validate_nodes


@pytest.fixture
def source(tmp_path):
    root = tmp_path/'source'
    (root/'data/chunk-000').mkdir(parents=True)
    (root/'meta/episodes/chunk-000').mkdir(parents=True)
    cameras=['observation.images.top','observation.images.wrist','observation.images.side']
    for camera in cameras:
        (root/f'videos/{camera}/chunk-000').mkdir(parents=True)
        path=root/f'videos/{camera}/chunk-000/file-000.mp4'
        with av.open(str(path), 'w') as out:
            stream=out.add_stream('libx264', rate=10)
            stream.width=64;stream.height=48;stream.pix_fmt='yuv420p'
            for i in range(140):
                frame=av.VideoFrame.from_ndarray(np.full((48,64,3),i*10%256,dtype=np.uint8),format='rgb24')
                for p in stream.encode(frame):out.mux(p)
            for p in stream.encode():out.mux(p)
    features={'action':{'dtype':'float32','shape':[2],'names':['x','y']},'observation.state':{'dtype':'float32','shape':[2]},
        **{camera:{'dtype':'video','shape':[48,64,3],'names':['height','width','channels'],
        'info':{'video.height':48,'video.width':64,'video.codec':'h264','video.pix_fmt':'yuv420p','video.fps':10,'video.channels':3,'has_audio':False}} for camera in cameras},
        **{k:{'dtype':'float32' if k=='timestamp' else 'int64','shape':[1]} for k in ('index','frame_index','episode_index','task_index','timestamp')}}
    data=[];episodes=[]
    for ep in range(28):
        for f in range(5):
            data.append({'index':ep*5+f,'frame_index':f,'episode_index':ep,'task_index':0,'timestamp':f/10,
                         'action':[ep+f/10,ep-f/10],'observation.state':[ep,ep]})
        epstats={'count':[5],'mean':[[[.2]],[[.2]],[[.2]]],'std':[[[.1]],[[.1]],[[.1]]],'min':[[[0]],[[0]],[[0]]],'max':[[[1]],[[1]],[[1]]]}
        episode={'episode_index':ep,'tasks':['insert'],'length':5,'data/chunk_index':0,'data/file_index':0,
            'dataset_from_index':ep*5,'dataset_to_index':ep*5+5,'meta/episodes/chunk_index':0,'meta/episodes/file_index':0}
        for camera in cameras:
            episode.update({f'videos/{camera}/chunk_index':0,f'videos/{camera}/file_index':0,
                f'videos/{camera}/from_timestamp':ep/2,f'videos/{camera}/to_timestamp':(ep+1)/2,
                **{f'stats/{camera}/{k}':v for k,v in epstats.items()}})
        episodes.append(episode)
    pq.write_table(pa.Table.from_pylist(data),root/'data/chunk-000/file-000.parquet')
    pq.write_table(pa.Table.from_pylist(episodes),root/'meta/episodes/chunk-000/file-000.parquet')
    import pandas as pd
    pd.DataFrame({'task_index':[0]},index=['insert']).to_parquet(root/'meta/tasks.parquet')
    dump(root/'meta/info.json',{'codebase_version':'v3.0','fps':10,'total_episodes':len(episodes),'total_frames':len(data),'total_tasks':1,'robot_type':'test',
        'features':features,'chunks_size':1000,'data_files_size_in_mb':100,'video_files_size_in_mb':200,
        'data_path':'data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet',
        'video_path':'videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4','splits':{'train':f'0:{len(episodes)}'}})
    dump(root/'meta/stats.json',{})
    return Dataset(root)


def calibrate(studio,ds):
    s=studio.state(ds)
    return studio.layout(ds,{'corners':s['corners'],'camera':s['camera'],'names':s['names']})


def test_sampling_is_capped_reproducible_and_no_backfill(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source)
    s=studio.state(source)
    s['labels']={str(i):{'region':0 if i<25 else 1,'revision':s['revision']} for i in range(28)}
    studio.save(source,s)
    a=studio.preview(source,42);b=studio.preview(source,42)
    assert a==b and a['total']==13
    assert len(a['regions'][0]['episodes'])==10 and len(a['regions'][1]['episodes'])==3
    assert not a['regions'][2]['episodes'] and len(set(a['episodes']))==13


def test_label_persistence_overwrite_clear_and_layout_review(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source)
    studio.label(source,0,2);studio.label(source,0,1)
    assert Studio(tmp_path/'runtime').state(source)['labels']['0']['region']==1
    assert studio.preview(source,1)['total']==1
    s=studio.state(source);s['nodes'][0][0][0]+=.01
    s.pop('mesh')
    studio.layout(source,s)
    assert studio.preview(source,1)['total']==0
    _, previous = studio.label(source,0,1)
    assert studio.preview(source,1)['total']==1
    studio.label(source,0,previous['region'],previous['revision'])
    assert studio.preview(source,1)['total']==0
    studio.label(source,0,1)
    studio.label(source,0,None)
    assert studio.preview(source,1)['total']==0
    with pytest.raises(ValueError):studio.label(source,999,1)


def test_export_keeps_all_frames_values_and_video_offsets(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source)
    studio.label(source,0,0);studio.label(source,2,8)
    plan=studio.preview(source,5)
    result=export_dataset(source,plan,tmp_path,'chosen')
    out=Dataset(result['path'])
    assert len(out.episodes)==2 and out.info['total_frames']==10
    for new,old in enumerate(plan['episodes']):
        assert out.table(new)['action'].to_pylist()==source.table(old)['action'].to_pylist()
        assert out.table(new)['observation.state'].to_pylist()==source.table(old)['observation.state'].to_pylist()
        for camera in source.cameras:
            assert out.video_start(new,camera)==source.video_start(old,camera)
            assert np.array_equal(np.array(out.first_image(new,camera)[0]),np.array(source.first_image(old,camera)[0]))
    assert out.cameras==source.cameras and len(list((Path(result['path'])/'videos').rglob('*.mp4')))==3
    manifest=json.loads((Path(result['path'])/'selection_manifest.json').read_text(encoding='utf-8'))
    assert manifest['layout']['nodes']==studio.state(source)['nodes']
    stats=json.loads((Path(result['path'])/'meta/stats.json').read_text())
    assert stats['action']['count']==[10] and stats['episode_index']['max']==[1]
    with pytest.raises(ValueError):export_dataset(source,plan,tmp_path,'chosen')
    with pytest.raises(ValueError):export_dataset(source,plan,tmp_path,'../escape')


def test_reject_crossed_grid():
    with pytest.raises(ValueError):validate_corners([[0,0],[1,1],[1,0],[0,1]])


def test_first_frames_are_episode_specific(source):
    means=[np.array(source.first_image(ep,source.cameras[0])[0]).mean() for ep in range(3)]
    assert means[0]<means[1]<means[2]


def test_legacy_layout_migrates_without_invalidating_labels(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source);studio.label(source,0,4)
    legacy=studio.state(source);legacy.pop('nodes');studio.save(source,legacy)
    loaded=studio.state(source)
    assert loaded['labels']==legacy['labels'] and loaded['revision']==legacy['revision']
    assert corners_from_nodes(loaded['nodes'])==legacy['corners']
    assert loaded['nodes']==nodes_from_corners(legacy['corners'])
    saved=studio.layout(source,loaded)
    assert saved['revision']==legacy['revision'] and studio.preview(source,42)['total']==1
    saved['names'][0]='自定义左上'
    assert studio.layout(source,saved)['revision']==legacy['revision']


def test_shared_node_changes_only_adjacent_cells_and_persists(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source);studio.label(source,0,4)
    state=studio.state(source);before=grid_cells(state['nodes'])
    state['nodes'][1][1]=[state['nodes'][1][1][0]+.04,state['nodes'][1][1][1]+.02]
    state.pop('mesh')
    saved=studio.layout(source,state)
    after=grid_cells(saved['nodes'])
    assert [i for i,(a,b) in enumerate(zip(before,after)) if a!=b]==[0,1,3,4]
    assert saved['revision']==1 and studio.preview(source,42)['total']==0
    assert Studio(studio.runtime).state(source)['nodes']==saved['nodes']
    assert studio.preview(source,42)['layout']['nodes']==saved['nodes']
    # A pre-upgrade browser must not silently replace a custom mesh with a regular grid.
    legacy={k:v for k,v in saved.items() if k not in ('nodes','mesh')}
    with pytest.raises(ValueError,match='刷新'):studio.layout(source,legacy)


@pytest.mark.parametrize('bad', ['cross','outside','collapsed','nan','shape'])
def test_invalid_nodes_cannot_overwrite_saved_layout(tmp_path,source,bad):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source)
    state=studio.state(source);original=studio.state(source)
    state.pop('mesh')
    if bad=='cross':state['nodes'][1][1]=[.99,.99]
    if bad=='outside':state['nodes'][0][0]=[-.1,.2]
    if bad=='collapsed':state['nodes'][1][1]=state['nodes'][1][2]
    if bad=='nan':state['nodes'][1][1]=[float('nan'),.5]
    if bad=='shape':state['nodes'].pop()
    with pytest.raises(ValueError):studio.layout(source,state)
    assert studio.state(source)==original


def test_perspective_grid_initialization():
    corners=[[.2,.2],[.8,.3],[.9,.85],[.1,.8]]
    nodes=validate_nodes(nodes_from_corners(corners))
    assert corners_from_nodes(nodes)==corners
    assert len(grid_cells(nodes))==9
    for r in range(3):
        for c in range(2):
            left,right=grid_cells(nodes)[r*3+c:r*3+c+2]
            assert left[1]==right[0] and left[2]==right[3]
