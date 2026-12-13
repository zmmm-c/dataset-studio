"""Conservative RGB contour assistance; percentages are image-plane footprint area."""
import cv2
import numpy as np


def scene_workspace(image):
    """Infer a conservative scene rectangle from amber tape and the light robot body."""
    rgb=np.asarray(image.convert('RGB'));height,width=rgb.shape[:2]
    hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV);h,s,v=cv2.split(hsv)
    amber=((h>=15)&(h<=26)&(s>=125)&(v>=65)&(v<=240)).astype(np.uint8)*255
    amber[:int(height*.1)]=0;amber[int(height*.8):]=0
    lines=cv2.HoughLinesP(cv2.Canny(amber,60,160),1,np.pi/180,threshold=35,minLineLength=int(min(width,height)*.13),maxLineGap=12)
    vertical=[];horizontal=[]
    for line in ([] if lines is None else lines[:,0]):
        x1,y1,x2,y2=map(float,line);dx,dy=abs(x2-x1),abs(y2-y1)
        if dy>dx*3 and .5*width<(x1+x2)/2<.9*width:vertical.append((dy,(x1+x2)/2,min(y1,y2),max(y1,y2)))
        if dx>dy*4 and .35*height<(y1+y2)/2<.75*height:horizontal.append((dx,(y1+y2)/2,min(x1,x2),max(x1,x2)))
    if not vertical:return [[.08,.08],[.92,.08],[.92,.88],[.08,.88]],'未可靠识别胶带，使用宽范围候选，请人工确认'
    _,right,top,bottom=max(vertical)
    if horizontal:
        near=[l for l in horizontal if abs(l[3]-right)<width*.15]
        if near:bottom=max(near)[1]
    pale=((s<65)&(v>135)).astype(np.uint8)*255
    pale[int(height*.45):]=0
    pale[:,:int(width*.2)]=0;pale[:,int(right):]=0
    count,_,stats,_=cv2.connectedComponentsWithStats(pale)
    robots=[r for r in stats[1:] if r[4]>width*height*.006 and r[2]>width*.06]
    left=float(max(robots,key=lambda r:r[4])[0]+max(robots,key=lambda r:r[4])[2]*.45) if robots else right-width*.35
    if right-left<width*.14:left=right-width*.3
    return [[max(0,left/width-.025),max(.02,top/height-.025)],
            [min(.98,right/width+.02),max(.02,top/height-.025)],
            [min(.98,right/width+.02),min(.95,bottom/height+.025)],
            [max(0,left/width-.025),min(.95,bottom/height+.025)]], '胶带线段与机械臂亮色区域的图像估计，请核对'


def polygon_mask(points,width,height):
    mask=np.zeros((height,width),np.uint8)
    cv2.fillPoly(mask,[np.rint(np.asarray(points)*[width-1,height-1]).astype(np.int32)],255)
    return mask


def detect_object(image,workspace,color='auto',seed=None):
    rgb=np.asarray(image.convert('RGB'));height,width=rgb.shape[:2]
    hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
    h,s,v=cv2.split(hsv)
    candidates={
        'green':((h>=35)&(h<=92)&(s>=55)&(v>=40)),
        'red':(((h<=10)|(h>=170))&(s>=100)&(v>=65)),
        'yellow':((h>=25)&(h<=38)&(s>=65)&(v>=130)),
        'blue':((h>=95)&(h<=135)&(s>=65)&(v>=45)),
    }
    if color not in ('auto',*candidates):raise ValueError('颜色选项无效')
    if seed is not None:
        p=np.asarray(seed,dtype=float)
        if p.shape!=(2,) or not np.isfinite(p).all() or (p<0).any() or (p>1).any():raise ValueError('选点必须位于图像内')
        x,y=np.rint(p*[width-1,height-1]).astype(int)
        hue=int(h[y,x]);dh=np.abs(h.astype(float)-hue);dh=np.minimum(dh,180-dh)
        candidates={'picked':(dh<12)&(s>max(30,int(s[y,x])-90))&(v>max(30,int(v[y,x])-95))}
    roi=polygon_mask(workspace,width,height)
    roi=cv2.dilate(roi,np.ones((41,41),np.uint8))
    found=[]
    for name,raw in candidates.items():
        if color!='auto' and seed is None and name!=color:continue
        mask=(raw.astype(np.uint8)*255)&roi
        mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
        contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area=cv2.contourArea(contour)
            if not width*height*.0004<area<width*height*.08:continue
            x,y,w,hh=cv2.boundingRect(contour)
            if max(w/hh,hh/w)>5:continue
            hull_area=cv2.contourArea(cv2.convexHull(contour))
            solidity=area/max(1,hull_area)
            if solidity<.65:continue
            if seed is not None and cv2.pointPolygonTest(contour,(float(seed[0]*(width-1)),float(seed[1]*(height-1))),True)<-4:continue
            approx=cv2.approxPolyDP(contour,.003*cv2.arcLength(contour,True),True)[:,0,:]
            if len(approx)<3:continue
            found.append((area*solidity,{'polygon':(approx/[width-1,height-1]).tolist(),'color':name,
                'method':'颜色连通轮廓，孔洞填平','quality':'需核对；遮挡时只反映可见轮廓','area_pixels':round(area)}))
    found.sort(key=lambda x:x[0],reverse=True)
    if not found:return {'polygon':None,'method':'未找到可靠候选','quality':'请点击物块表面或手动画轮廓'}
    best=found[0][1]
    if len(found)>1 and found[1][0]>.55*found[0][0]:best['quality']='存在多个候选，请核对或点击目标物块'
    best['candidates']=len(found)
    return best


def validate_polygon(points):
    pts=np.asarray(points,dtype=float)
    if pts.ndim!=2 or pts.shape[1]!=2 or not 3<=len(pts)<=400 or not np.isfinite(pts).all() or (pts<0).any() or (pts>1).any():
        raise ValueError('物块轮廓需要 3–400 个图像内的点')
    def orient(a,b,c):return float((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))
    n=len(pts)
    for i in range(n):
        a,b=pts[i],pts[(i+1)%n]
        if np.linalg.norm(a-b)<1e-8:raise ValueError('轮廓中有重复点')
        for j in range(i+1,n):
            if j==i+1 or (i==0 and j==n-1):continue
            c,d=pts[j],pts[(j+1)%n]
            if (np.maximum(np.minimum(a,b),np.minimum(c,d))>np.minimum(np.maximum(a,b),np.maximum(c,d))+1e-10).any():continue
            if orient(a,b,c)*orient(a,b,d)<=0 and orient(c,d,a)*orient(c,d,b)<=0:raise ValueError('轮廓边线不能交叉')
    if abs(cv2.contourArea(pts.astype(np.float32)))<1e-6:raise ValueError('轮廓面积过小')
    return pts.tolist()


def overlap_report(polygon,mesh,width,height):
    polygon=validate_polygon(polygon)
    # Assign pixel centers to at most one region: avoid counting shared rasterized edges twice.
    mask=polygon_mask(polygon,width,height)>0
    labels=np.full((height,width),-1,dtype=np.int32)
    for i,c in enumerate(mesh['cells']):
        region=polygon_mask([mesh['vertices'][v] for v in c],width,height)>0
        labels[region&(labels<0)]=i
    total=int(mask.sum());counts=np.bincount(labels[mask]+1,minlength=len(mesh['cells'])+1)
    moments=cv2.moments(np.asarray(polygon,dtype=np.float32))
    center=[moments['m10']/moments['m00'],moments['m01']/moments['m00']]
    hits=[];distances=[]
    for i,c in enumerate(mesh['cells']):
        pts=np.asarray([mesh['vertices'][v] for v in c],dtype=np.float32)*[width-1,height-1]
        distance=cv2.pointPolygonTest(pts.astype(np.float32),(center[0]*(width-1),center[1]*(height-1)),True)
        if distance>=-1e-5:hits.append(i)
        distances.append(abs(distance))
    shares=[round(float(v)/total*100,3) for v in counts[1:]]
    best=int(np.argmax(shares));center_region=hits[0] if len(hits)==1 else None
    boundary=len(hits)!=1 or min(distances)<2 or shares[best]<60
    return {'shares':shares,'outside':round(float(counts[0])/total*100,3),'center':center,
            'center_region':center_region,'largest_region':best if shares[best]>0 else None,
            'boundary':boundary,'basis':'物块外轮廓在图像平面上的像素面积，孔洞填平；不是实际桌面面积或识别置信度'}


def estimate_workspace(images,seed,color='auto',progress=lambda *a:None):
    """Expand a scene/tape seed to include all detected episode-start footprints."""
    bounds=np.asarray(seed,dtype=float)
    points=[*bounds.tolist()];detected=[];missed=[];failures=[]
    search_lo=np.maximum(0,bounds.min(axis=0)-[.14,.10]);search_hi=np.minimum(1,bounds.max(axis=0)+[.10,.06])
    search=[search_lo.tolist(),[float(search_hi[0]),float(search_lo[1])],search_hi.tolist(),[float(search_lo[0]),float(search_hi[1])]]
    for done,(ep,image_or_error) in enumerate(images,1):
        if isinstance(image_or_error,Exception):failures.append(ep);progress(done,ep);continue
        result=detect_object(image_or_error,search,color)
        if result.get('polygon'):
            points.extend(result['polygon']);detected.append(ep)
        else:missed.append(ep)
        progress(done,ep)
    pts=np.asarray(points);lo=np.maximum(0,pts.min(axis=0)-.015);hi=np.minimum(1,pts.max(axis=0)+.015)
    return {'corners':[lo.tolist(),[float(hi[0]),float(lo[1])],hi.tolist(),[float(lo[0]),float(hi[1])]],
            'detected':len(detected),'total':len(detected)+len(missed)+len(failures),'missed':missed,'failures':failures,
            'note':'胶带/机械臂参考范围 + 可识别物块的首帧位置并集；未识别或遮挡轨迹需人工检查。'}
