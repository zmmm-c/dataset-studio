import copy
import json

import cv2
import numpy as np
import pytest
from PIL import Image

from core import Studio, export_dataset
from mesh_geometry import make_mesh, polygon_area, validate_mesh, validate_workspace_mesh
from vision import detect_object, overlap_report, validate_polygon, estimate_workspace
from test_studio import source, calibrate


@pytest.mark.parametrize('count',[1,2,5,7,11,17,64])
def test_arbitrary_count_partitions_fill_workspace_without_holes(count):
    workspace=[[.15,.1],[.85,.2],[.9,.9],[.1,.85]]
    mesh=make_mesh(workspace,count)
    assert len(mesh['cells'])==count
    validate_workspace_mesh(mesh,workspace)
    assert sum(polygon_area([mesh['vertices'][v] for v in cell]) for cell in mesh['cells'])==pytest.approx(polygon_area(workspace),abs=1e-7)


def test_remainder_row_can_be_selected_for_odd_region_layout():
    workspace=[[.1,.1],[.9,.1],[.9,.9],[.1,.9]]
    def row_counts(mesh):
        ys=[np.mean([mesh['vertices'][v][1] for v in cell]) for cell in mesh['cells']]
        bands=[]
        for y in sorted(ys):
            if not bands or min(abs(y-previous) for previous in bands[-1][1])>.12:
                bands.append([int(1),[y]])
            else:
                bands[-1][0]+=1;bands[-1][1].append(y)
        return [row[0] for row in bands]
    assert row_counts(make_mesh(workspace,7,0))==[3,2,2]
    assert row_counts(make_mesh(workspace,7,2))==[2,2,3]


def body_for(studio,source,count):
    state=studio.state(source)
    return {'mesh':make_mesh(state['workspace'],count),'workspace':state['workspace'],
            'names':[f'R{i}' for i in range(count)],'quotas':[3]*count,'camera':state['camera'],
            'base_revision':state['revision']}


def test_dynamic_quotas_no_backfill_and_quota_only_keeps_labels(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source)
    body=body_for(studio,source,7);studio.layout(source,body)
    for ep in range(20):studio.label(source,ep,0 if ep<15 else 6)
    s=studio.state(source)
    body.update(base_revision=s['revision'],quotas=[4,0,2,2,2,2,8])
    updated=studio.layout(source,body)
    assert updated['revision']==s['revision']
    plan=studio.preview(source,42)
    assert plan['target']==20 and plan['total']==9
    assert len(plan['regions'][0]['episodes'])==4 and len(plan['regions'][6]['episodes'])==5
    assert studio.preview(source,42)==plan
    result=export_dataset(source,plan,tmp_path,'seven_regions')
    manifest=json.loads((tmp_path/'seven_regions/selection_manifest.json').read_text(encoding='utf-8'))
    assert len(manifest['layout']['mesh']['cells'])==7
    assert manifest['layout']['quotas']==body['quotas']
    assert result['episodes']==9


def test_uncertain_label_is_review_queue_and_never_exported(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source);studio.label(source,0,-2)
    assert studio.state(source)['labels']['0']['region']==-2
    assert studio.preview(source,0)['total']==0
    studio.label(source,0,1)
    assert studio.preview(source,0)['total']==1


def test_clear_labels_backup_preserves_layout_other_dataset_and_outlines(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source);studio.label(source,0,2)
    outline=[[.2,.2],[.3,.2],[.3,.3],[.2,.3]]
    studio.outline(source,0,source.cameras[0],outline)
    before=studio.state(source);after,path=studio.reset_labels(source)
    assert after['labels']=={}
    assert all(after[k]==before[k] for k in before if k!='labels')
    with open(path,encoding='utf-8') as f:assert json.load(f)==before


def test_changed_region_count_requires_review_and_stale_requests_rejected(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source);studio.label(source,0,8)
    old=studio.state(source);body=body_for(studio,source,5);new=studio.layout(source,body)
    assert new['labels']==old['labels'] and studio.preview(source,0)['total']==0
    with pytest.raises(ValueError):studio.label(source,1,8)
    with pytest.raises(ValueError):studio.label(source,1,2,base_revision=old['revision'])
    with pytest.raises(ValueError):studio.layout(source,body)


def test_legacy_custom_nodes_can_still_be_edited_without_discarding_grid(tmp_path,source):
    studio=Studio(tmp_path/'runtime');calibrate(studio,source);studio.label(source,0,4)
    state=studio.state(source)
    state['mesh']['vertices'][5][0]+=.01
    state['base_revision']=state['revision']
    state['layout_version']=2
    new=studio.layout(source,state)
    assert new['mesh']==state['mesh'] and new['layout_version']==2
    assert new['revision']==1 and new['labels']['0']['revision']==0


def test_outside_and_crossed_layouts_rejected():
    workspace=[[.1,.1],[.9,.1],[.9,.9],[.1,.9]];mesh=make_mesh(workspace,7)
    outside=copy.deepcopy(mesh);outside['vertices'][0]=[0,0]
    with pytest.raises(ValueError):validate_workspace_mesh(outside,workspace)
    broken=copy.deepcopy(mesh);broken['vertices'][5]=[.99,.99]
    with pytest.raises(ValueError):validate_mesh(broken)


def test_overlap_split_and_outside_share_are_not_renormalized():
    workspace=[[.2,.1],[.8,.1],[.8,.9],[.2,.9]];mesh=make_mesh(workspace,2)
    polygon=[[.05,.3],[.95,.3],[.95,.7],[.05,.7]]
    r=overlap_report(polygon,mesh,1000,800)
    assert sum(r['shares'])+r['outside']==pytest.approx(100,abs=.01)
    assert r['outside']==pytest.approx(33.33,abs=.5)
    assert r['shares'][0]==pytest.approx(r['shares'][1],abs=.3)
    assert r['center']==pytest.approx([.5,.5],abs=.0001) and r['boundary']


def test_color_detection_uses_outer_footprint_and_manual_polygon_validation():
    rgb=np.full((200,300,3),[180,140,80],dtype=np.uint8)
    cv2.rectangle(rgb,(100,60),(160,120),(40,170,65),-1)
    cv2.circle(rgb,(130,90),12,(180,140,80),-1)
    im=Image.fromarray(rgb);workspace=[[.05,.05],[.95,.05],[.95,.95],[.05,.95]]
    result=detect_object(im,workspace,'green')
    assert result['polygon'] and result['area_pixels']>3300
    report=overlap_report(result['polygon'],make_mesh(workspace,1),300,200)
    assert report['shares'][0]==100 and report['outside']==0
    with pytest.raises(ValueError):validate_polygon([[.1,.1],[.9,.9],[.9,.1],[.1,.9]])
    estimate=estimate_workspace([(0,im),(1,Image.new('RGB',(300,200),'gray'))],workspace)
    assert estimate['total']==2 and estimate['detected']==1 and estimate['missed']==[1]
