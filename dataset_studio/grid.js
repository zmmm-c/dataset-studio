'use strict';
const GridGeometry = (() => {
  function fromCorners(corners) {
    const [[x0,y0],[x1,y1],[x2,y2],[x3,y3]]=corners;
    const dx1=x1-x2,dx2=x3-x2,dx3=x0-x1+x2-x3,dy1=y1-y2,dy2=y3-y2,dy3=y0-y1+y2-y3;
    const det=dx1*dy2-dx2*dy1;
    const g=Math.abs(det)>1e-12?(dx3*dy2-dx2*dy3)/det:0;
    const h=Math.abs(det)>1e-12?(dx1*dy3-dx3*dy1)/det:0;
    const nodes=Array.from({length:4},(_,r)=>Array.from({length:4},(_,c)=>{
      const u=c/3,v=r/3,w=g*u+h*v+1;
      return [((x1-x0+g*x1)*u+(x3-x0+h*x3)*v+x0)/w,((y1-y0+g*y1)*u+(y3-y0+h*y3)*v+y0)/w];
    }));
    [[0,0],[0,3],[3,3],[3,0]].forEach(([r,c],i)=>nodes[r][c]=[...corners[i]]);
    return nodes;
  }
  const corners=nodes=>[nodes[0][0],nodes[0][3],nodes[3][3],nodes[3][0]].map(p=>[...p]);
  const cells=nodes=>Array.from({length:9},(_,i)=>{const r=Math.floor(i/3),c=i%3;return [nodes[r][c],nodes[r][c+1],nodes[r+1][c+1],nodes[r+1][c]];});
  const cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  const area=cell=>cell.reduce((sum,p,i)=>{const q=cell[(i+1)%4];return sum+p[0]*q[1]-p[1]*q[0];},0)/2;
  function isValid(nodes) {
    if(!Array.isArray(nodes)||nodes.length!==4||nodes.some(row=>!Array.isArray(row)||row.length!==4||row.some(p=>!Array.isArray(p)||p.length!==2||p.some(v=>!Number.isFinite(v)||v<0||v>1))))return false;
    if(cells(nodes).some(cell=>area(cell)<=1e-5||cell.some((p,i)=>cross(p,cell[(i+1)%4],cell[(i+2)%4])<=1e-7)))return false;
    const edges=[];
    for(let r=0;r<4;r++)for(let c=0;c<3;c++)edges.push([r*4+c,r*4+c+1]);
    for(let r=0;r<3;r++)for(let c=0;c<4;c++)edges.push([r*4+c,(r+1)*4+c]);
    const flat=nodes.flat();
    for(let i=0;i<edges.length;i++)for(let j=i+1;j<edges.length;j++){
      const [a,b]=edges[i],[c,d]=edges[j];if(new Set([a,b,c,d]).size<4)continue;
      const [p,q,u,v]=[a,b,c,d].map(k=>flat[k]);
      if([0,1].some(k=>Math.max(Math.min(p[k],q[k]),Math.min(u[k],v[k]))>Math.min(Math.max(p[k],q[k]),Math.max(u[k],v[k]))+1e-10))continue;
      if(cross(p,q,u)*cross(p,q,v)<=0&&cross(u,v,p)*cross(u,v,q)<=0)return false;
    }
    return true;
  }
  return {fromCorners,corners,cells,area,isValid};
})();
