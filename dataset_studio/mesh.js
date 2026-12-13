'use strict';
const Mesh = (() => {
  const copy=x=>structuredClone(x);
  const cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  const area=p=>p.reduce((s,a,i)=>{const b=p[(i+1)%p.length];return s+a[0]*b[1]-a[1]*b[0];},0)/2;
  const polygons=m=>m.cells.map(c=>c.map(i=>m.vertices[i]));
  function edges(m){const es=new Map();for(const c of m.cells)for(let i=0;i<c.length;i++){const a=c[i],b=c[(i+1)%c.length],key=[a,b].sort((x,y)=>x-y).join(',');const e=es.get(key);if(e)e.count++;else es.set(key,{a,b,count:1});}return [...es.values()];}
  const boundary=m=>new Set(edges(m).filter(e=>e.count===1).flatMap(e=>[e.a,e.b]));
  function valid(m){
    if(!m?.vertices?.length||!m.cells?.length||m.vertices.some(p=>p.length!==2||p.some(v=>!Number.isFinite(v)||v < -1e-8||v > 1+1e-8)))return false;
    if(polygons(m).some(p=>area(p)<=1e-6))return false;
    const es=edges(m),p=m.vertices;
    for(const e of es)if(Math.hypot(p[e.a][0]-p[e.b][0],p[e.a][1]-p[e.b][1])<1e-6)return false;
    for(let i=0;i<es.length;i++)for(let j=i+1;j<es.length;j++){
      const {a,b}=es[i],{a:c,b:d}=es[j];
      if(new Set([a,b,c,d]).size<4){
        const common=[a,b].find(v=>v===c||v===d),u=a===common?b:a,v=c===common?d:c;
        if(Math.abs(cross(p[common],p[u],p[v]))<1e-12&&(p[u][0]-p[common][0])*(p[v][0]-p[common][0])+(p[u][1]-p[common][1])*(p[v][1]-p[common][1])>0)return false;
        continue;
      }
      if([0,1].some(k=>Math.max(Math.min(p[a][k],p[b][k]),Math.min(p[c][k],p[d][k]))>Math.min(Math.max(p[a][k],p[b][k]),Math.max(p[c][k],p[d][k]))+1e-10))continue;
      if(cross(p[a],p[b],p[c])*cross(p[a],p[b],p[d])<=0&&cross(p[c],p[d],p[a])*cross(p[c],p[d],p[b])<=0)return false;
    }
    return true;
  }
  function center(p){let x=0,y=0,s=0;for(let i=0;i<p.length;i++){const a=p[i],b=p[(i+1)%p.length],v=a[0]*b[1]-b[0]*a[1];x+=(a[0]+b[0])*v;y+=(a[1]+b[1])*v;s+=v;}return s?[x/(3*s),y/(3*s)]:p[0];}
  function contains(p,point){let inside=false;for(let i=0,j=p.length-1;i<p.length;j=i++){const a=p[i],b=p[j];if((a[1]>point[1])!==(b[1]>point[1])&&point[0]<(b[0]-a[0])*(point[1]-a[1])/(b[1]-a[1])+a[0])inside=!inside;}return inside;}
  function project(corners,u,v){const [[x0,y0],[x1,y1],[x2,y2],[x3,y3]]=corners,dx1=x1-x2,dx2=x3-x2,dx3=x0-x1+x2-x3,dy1=y1-y2,dy2=y3-y2,dy3=y0-y1+y2-y3,det=dx1*dy2-dx2*dy1;const g=Math.abs(det)>1e-12?(dx3*dy2-dx2*dy3)/det:0,h=Math.abs(det)>1e-12?(dx1*dy3-dx3*dy1)/det:0,w=g*u+h*v+1;return [((x1-x0+g*x1)*u+(x3-x0+h*x3)*v+x0)/w,((y1-y0+g*y1)*u+(y3-y0+h*y3)*v+y0)/w];}
  function uv(corners,p){
    // Invert the projective transform via its 2 x 2 linear system for this point.
    const q0=project(corners,0,0),[[x0,y0],[x1,y1],[x2,y2],[x3,y3]]=corners;
    const dx1=x1-x2,dx2=x3-x2,dx3=x0-x1+x2-x3,dy1=y1-y2,dy2=y3-y2,dy3=y0-y1+y2-y3,det=dx1*dy2-dx2*dy1;
    const g=Math.abs(det)>1e-12?(dx3*dy2-dx2*dy3)/det:0,h=Math.abs(det)>1e-12?(dx1*dy3-dx3*dy1)/det:0;
    const a=x1-x0+g*x1-p[0]*g,b=x3-x0+h*x3-p[0]*h,c=y1-y0+g*y1-p[1]*g,d=y3-y0+h*y3-p[1]*h,k=a*d-b*c;
    return [(d*(p[0]-q0[0])-b*(p[1]-q0[1]))/k,(-c*(p[0]-q0[0])+a*(p[1]-q0[1]))/k];
  }
  function clampBoundary(workspace,old,point){
    const t=uv(workspace,old),next=uv(workspace,point),eps=1e-5;
    if(Math.abs(t[0])<eps)next[0]=0;if(Math.abs(t[0]-1)<eps)next[0]=1;
    if(Math.abs(t[1])<eps)next[1]=0;if(Math.abs(t[1]-1)<eps)next[1]=1;
    return project(workspace,...next.map(x=>Math.max(0,Math.min(1,x))));
  }
  return {copy,area,polygons,edges,boundary,valid,center,contains,project,uv,clampBoundary};
})();
