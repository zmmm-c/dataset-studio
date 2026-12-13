"""Shared polygon mesh for any region count, including T junctions."""
import math
from collections import Counter

import cv2
import numpy as np

MAX_REGIONS = 64


def polygon_area(points):
    p = np.asarray(points, dtype=float)
    return float(np.sum(p[:, 0]*np.roll(p[:, 1], -1)-p[:, 1]*np.roll(p[:, 0], -1))*.5)


def legacy_mesh(nodes):
    rows, cols = len(nodes)-1, len(nodes[0])-1
    return {'vertices': [p[:] for row in nodes for p in row],
            'cells': [[r*(cols+1)+c, r*(cols+1)+c+1, (r+1)*(cols+1)+c+1, (r+1)*(cols+1)+c]
                      for r in range(rows) for c in range(cols)]}


def make_mesh(corners, count, odd_row=0):
    if type(count) is not int or not 1 <= count <= MAX_REGIONS:
        raise ValueError(f'区域数量须为 1–{MAX_REGIONS} 的整数')
    rows = max(1, round(math.sqrt(count)))
    if type(odd_row) is not int or not 0 <= odd_row < rows:
        raise ValueError(f'余数起始行须为 1–{rows}')
    amounts = [count//rows for _ in range(rows)]
    for offset in range(count % rows):
        amounts[(odd_row+offset)%rows] += 1
    rectangles, coordinates = [], set()
    y = 0
    for n in amounts:
        bottom = y+n/count
        for c in range(n):
            rect = [(c/n,y),((c+1)/n,y),((c+1)/n,bottom),(c/n,bottom)]
            rectangles.append(rect)
            coordinates.update((round(x,12),round(v,12)) for x,v in rect)
        y = bottom
    vertices = sorted(coordinates, key=lambda p:(p[1],p[0]))
    cells = []
    for rect in rectangles:
        cell = []
        for a,b in zip(rect,rect[1:]+rect[:1]):
            v = np.subtract(b,a); length = float(np.dot(v,v))
            on_edge = []
            for i,p in enumerate(vertices):
                d = np.subtract(p,a); t = float(np.dot(d,v)/length)
                if -1e-10 <= t < 1-1e-10 and abs(v[0]*d[1]-v[1]*d[0]) < 1e-10:
                    on_edge.append((t,i))
            cell.extend(i for _,i in sorted(on_edge))
        cells.append(cell)
    transform=cv2.getPerspectiveTransform(np.float32([[0,0],[1,0],[1,1],[0,1]]),np.float32(corners))
    mapped=cv2.perspectiveTransform(np.array([vertices],dtype=np.float64),transform)[0].tolist()
    return validate_mesh({'vertices':mapped,'cells':cells})


def boundary_indices(mesh):
    edges=Counter(tuple(sorted((a,b))) for c in mesh['cells'] for a,b in zip(c,c[1:]+c[:1]))
    return set(v for edge,n in edges.items() if n==1 for v in edge)


def validate_mesh(mesh):
    try:
        points=np.asarray(mesh['vertices'],dtype=float)
        cells=mesh['cells']
    except (KeyError,TypeError,ValueError) as e:
        raise ValueError('分区网格格式不正确') from e
    if points.ndim!=2 or points.shape[1]!=2 or not 3<=len(points)<=400 or not np.isfinite(points).all() or (points < -1e-8).any() or (points > 1+1e-8).any():
        raise ValueError('节点必须位于图像内')
    if not isinstance(cells,list) or not 1<=len(cells)<=MAX_REGIONS:
        raise ValueError('区域数量无效')
    directed=[]
    used=set()
    for c in cells:
        if not isinstance(c,list) or len(c)<3 or len(c)!=len(set(c)) or any(type(i) is not int or i<0 or i>=len(points) for i in c):
            raise ValueError('区域节点索引无效')
        if polygon_area(points[c])<=1e-6:
            raise ValueError('区域不能翻转或被挤压为零面积')
        used.update(c);directed.extend(zip(c,c[1:]+c[:1]))
    edges=Counter(tuple(sorted(e)) for e in directed)
    if used!=set(range(len(points))) or any(n>2 for n in edges.values()) or len(points)-len(edges)+len(cells)!=1:
        raise ValueError('分区须连通且没有空隙')
    for (a,b),n in edges.items():
        if n==2 and not ((a,b) in directed and (b,a) in directed):
            raise ValueError('相邻区域必须共享相同边界')
        if np.linalg.norm(points[a]-points[b])<1e-6:
            raise ValueError('相邻节点不能重合')
    def orient(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    es=list(edges)
    for i,(a,b) in enumerate(es):
        for c,d in es[i+1:]:
            if len({a,b,c,d})<4:
                common=next(iter({a,b}&{c,d}));u=b if a==common else a;v=d if c==common else c
                if abs(orient(points[common],points[u],points[v]))<1e-12 and np.dot(points[u]-points[common],points[v]-points[common])>0:
                    raise ValueError('相邻网格线不能折返重叠')
                continue
            p,q,u,v=points[[a,b,c,d]]
            if (np.maximum(np.minimum(p,q),np.minimum(u,v))>np.minimum(np.maximum(p,q),np.maximum(u,v))+1e-10).any():continue
            if orient(p,q,u)*orient(p,q,v)<=0 and orient(u,v,p)*orient(u,v,q)<=0:
                raise ValueError('网格线不能交叉或重叠')
    # All boundary vertices must form one closed loop.
    border=[e for e,n in edges.items() if n==1];graph={}
    for a,b in border:graph.setdefault(a,[]).append(b);graph.setdefault(b,[]).append(a)
    if any(len(v)!=2 for v in graph.values()):raise ValueError('大区域边界不闭合')
    seen=set();stack=[next(iter(graph))]
    while stack:
        v=stack.pop()
        if v not in seen:seen.add(v);stack.extend(graph[v])
    if seen!=set(graph):raise ValueError('分区不能有孔洞或分离区域')
    return {'vertices':points.tolist(),'cells':cells}


def workspace_for_mesh(mesh):
    pts=np.asarray(mesh['vertices'])
    lo,hi=pts.min(axis=0),pts.max(axis=0)
    return [lo.tolist(),[float(hi[0]),float(lo[1])],hi.tolist(),[float(lo[0]),float(hi[1])]]


def validate_workspace_mesh(mesh,workspace):
    boundary=np.asarray(workspace,dtype=np.float32)
    if any(cv2.pointPolygonTest(boundary,tuple(p),True)<-1e-7 for p in mesh['vertices']):
        raise ValueError('所有区域节点必须位于大范围内')
    outer=polygon_area(workspace)
    covered=sum(polygon_area([mesh['vertices'][i] for i in c]) for c in mesh['cells'])
    if abs(covered-outer)>max(1e-7,outer*1e-5):
        raise ValueError('细分区域必须完整覆盖大范围；请先按当前范围重新生成分区')
