"""Normalized 4 x 4 shared nodes describing nine editable quadrilateral cells."""
import numpy as np


def nodes_from_corners(corners):
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = corners
    dx1, dx2, dx3 = x1-x2, x3-x2, x0-x1+x2-x3
    dy1, dy2, dy3 = y1-y2, y3-y2, y0-y1+y2-y3
    det = dx1*dy2-dx2*dy1
    g = (dx3*dy2-dx2*dy3)/det if abs(det) > 1e-12 else 0
    h = (dx1*dy3-dx3*dy1)/det if abs(det) > 1e-12 else 0
    nodes = []
    for r in range(4):
        row = []
        for c in range(4):
            u, v = c/3, r/3
            w = g*u+h*v+1
            row.append([((x1-x0+g*x1)*u+(x3-x0+h*x3)*v+x0)/w,
                        ((y1-y0+g*y1)*u+(y3-y0+h*y3)*v+y0)/w])
        nodes.append(row)
    # Keep corners exact so merely opening/saving an old layout does not change it.
    for r, c, point in [(0, 0, corners[0]), (0, 3, corners[1]),
                         (3, 3, corners[2]), (3, 0, corners[3])]:
        nodes[r][c] = list(point)
    return nodes


def corners_from_nodes(nodes):
    return [list(nodes[0][0]), list(nodes[0][3]), list(nodes[3][3]), list(nodes[3][0])]


def grid_cells(nodes):
    return [[nodes[r][c], nodes[r][c+1], nodes[r+1][c+1], nodes[r+1][c]]
            for r in range(3) for c in range(3)]


def validate_nodes(nodes):
    pts = np.asarray(nodes, dtype=float)
    if pts.shape != (4, 4, 2) or not np.isfinite(pts).all() or (pts < 0).any() or (pts > 1).any():
        raise ValueError('网格须包含 4 × 4 个节点，且全部位于图像范围内')
    for cell in grid_cells(pts):
        cell = np.asarray(cell)
        edges = np.roll(cell, -1, axis=0)-cell
        cross = edges[:, 0]*np.roll(edges, -1, axis=0)[:, 1]-edges[:, 1]*np.roll(edges, -1, axis=0)[:, 0]
        area = .5*(np.dot(cell[:, 0], np.roll(cell[:, 1], -1))-np.dot(cell[:, 1], np.roll(cell[:, 0], -1)))
        if (cross <= 1e-7).any() or area <= 1e-5:
            raise ValueError('节点不能交叉或挤压格子；请保持每个区域为有面积的凸四边形')

    def orient(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

    edges = [(r*4+c, r*4+c+1) for r in range(4) for c in range(3)]
    edges += [(r*4+c, (r+1)*4+c) for r in range(3) for c in range(4)]
    flat = pts.reshape(16, 2)
    for i, (a, b) in enumerate(edges):
        for c, d in edges[i+1:]:
            if len({a, b, c, d}) < 4:
                continue
            p, q, u, v = flat[[a, b, c, d]]
            if (np.maximum(np.minimum(p, q), np.minimum(u, v)) > np.minimum(np.maximum(p, q), np.maximum(u, v))+1e-10).any():
                continue
            o = [orient(p, q, u), orient(p, q, v), orient(u, v, p), orient(u, v, q)]
            if o[0]*o[1] <= 0 and o[2]*o[3] <= 0:
                raise ValueError('网格线不能交叉或重叠')
    return pts.tolist()
