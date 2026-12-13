'use strict';
const $=id=>document.getElementById(id);
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const S={catalog:[],ds:null,state:null,episodes:[],current:null,token:'',busy:false,ready:false,editing:false,mesh:null,workspace:null,names:[],quotas:[],camera:'',history:[],gridHistory:[],mode:'regions',imageSeq:0,analysisSeq:0,analysis:null,analysisPolygon:null,defaults:null,defaultKey:'',defaultApplied:false,outlineMode:null,draft:[],plan:null,job:null,layoutVersion:2};
let toastTimer,imageURL,drag=null,analysisTimer;
function toast(message,error=false){$('toast').textContent=message;$('toast').className='visible'+(error?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').className='',error?8000:2800);}
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Studio-Token':S.token},body:JSON.stringify(body)}:{});const j=await r.json();if(!r.ok)throw Error(j.error||'请求失败');return j;}
function valid(label){return label&&label.revision===S.state.revision&&(label.region<0||label.region<S.state.names.length);}
function regionName(label){return !label?'未分类':!valid(label)?'待复核':label.region===-2?'难判断 · 待复核':label.region===-1?'暂不纳入':S.state.names[label.region];}
function counts(){const c=Array(S.state.names.length).fill(0);let excluded=0,review=0,uncertain=0;for(const label of Object.values(S.state.labels)){if(!valid(label)){review++;continue;}if(label.region===-2)uncertain++;else if(label.region===-1)excluded++;else c[label.region]++;}return {c,excluded,review,uncertain};}
function resetDraft(){S.mesh=Mesh.copy(S.state.mesh);S.workspace=Mesh.copy(S.state.workspace);S.names=[...S.state.names];S.quotas=[...S.state.quotas];S.camera=S.state.camera;S.layoutVersion=S.state.layout_version;}
function gridFeedback(message,invalid=false){$('gridFeedback').textContent=message;$('gridFeedback').classList.toggle('invalid',invalid);}
function snapshot(){return Mesh.copy({mesh:S.mesh,workspace:S.workspace,names:S.names,quotas:S.quotas,layoutVersion:S.layoutVersion});}
function remember(){S.planningTouched=true;S.gridHistory.push(snapshot());if(S.gridHistory.length>100)S.gridHistory.shift();}
function restore(snapshot){Object.assign(S,Mesh.copy(snapshot));renderSettings();drawGrid();scheduleAnalysis();}
function renderSettings(){
 $('regionCount').value=S.mesh.cells.length;$('totalQuota').value=S.quotas.reduce((a,b)=>a+b,0);$('meshInfo').textContent=`${S.mesh.cells.length} 个区域 · ${S.mesh.vertices.length} 个共享节点`;
 $('modeWorkspace').classList.toggle('active',S.mode==='workspace');$('modeRegions').classList.toggle('active',S.mode==='regions');
 const c=counts().c,same=JSON.stringify(S.mesh)===JSON.stringify(S.state.mesh)&&S.camera===S.state.camera;
 $('regionSettings').innerHTML=S.names.map((n,i)=>`<div class="region-setting"><input aria-label="区域 ${i+1} 名称" data-name="${i}" maxlength="20" value="${esc(n)}"><input aria-label="区域 ${i+1} 抽样数" data-quota="${i}" type="number" min="0" max="100000" value="${S.quotas[i]}"><span>${same?`${c[i]} / ${Math.min(c[i],S.quotas[i])}`:'保存后需复核'}</span></div>`).join('');
 $('regionSettings').querySelectorAll('[data-name]').forEach(el=>el.oninput=()=>{S.planningTouched=true;S.names[+el.dataset.name]=el.value;});
 $('regionSettings').querySelectorAll('[data-quota]').forEach(el=>el.oninput=()=>{S.planningTouched=true;S.quotas[+el.dataset.quota]=Number(el.value);$('totalQuota').value=S.quotas.reduce((a,b)=>a+b,0);});
}
function beginCalibration(){if(!S.ds||S.busy)return;S.editing=true;resetDraft();S.gridHistory=[];S.mode=S.state.calibrated?'regions':'workspace';S.defaultApplied=false;S.planningTouched=false;renderSettings();gridFeedback('编辑中的布局为预览；右侧统计与导出在保存后更新。');render();loadDefaults();}
async function loadDefaults(){
 const id=S.ds.id,camera=S.camera,key=id+':'+camera,sequence=(S.defaultSeq||0)+1;S.defaultSeq=sequence;S.defaultKey=key;S.defaults=null;$('defaultStatus').textContent='正在检查全部轨迹的首帧位置…';$('applyDefault').disabled=true;
 async function poll(){try{if(S.defaultKey!==key||S.defaultSeq!==sequence)return;const j=await api('/api/defaults?'+new URLSearchParams({id,camera}));if(S.defaultKey!==key||S.defaultSeq!==sequence)return;S.defaults=j;
   if(j.status==='running'){$('defaultStatus').textContent=`正在扫描 ${j.done} / ${j.total} 条首帧；可先手动规划。`;setTimeout(poll,1200);return;}
   if(j.status==='error'){$('defaultStatus').textContent='自动范围估计失败：'+j.error+'。请手动调整大范围。';return;}
   const r=j.result;$('defaultStatus').textContent=`已扫描 ${r.total} 条，可识别 ${r.detected} 条。${j.seed_method}；已扩展以包含识别到的初始物块。`;
   const missed=[...r.missed,...r.failures];$('defaultMissed').hidden=!missed.length;$('defaultMissedList').textContent=missed.map(i=>'#'+i).join(' · ');$('applyDefault').disabled=false;
   if(S.editing&&!S.state.calibrated&&!S.planningTouched&&!drag&&!S.busy&&!S.defaultApplied){S.defaultApplied=true;await useDefault(false);}
 }catch(e){if(S.defaultKey===key)$('defaultStatus').textContent='默认范围读取失败：'+e.message;}}
 await poll();
}
async function buildMesh(count,workspace=S.workspace){const oddRow=Math.max(0,Number($('oddRow').value||1)-1);const result=await api('/api/mesh',{id:S.ds.id,count,workspace,odd_row:oddRow});return result.mesh;}
async function useDefault(reset=false){
 if(!S.defaults||S.defaults.status!=='done'){toast('默认范围仍在扫描，请稍后重试',true);return;}
 if(S.busy)return;S.busy=true;try{const workspace=Mesh.copy(S.defaults.result.corners),mesh=await buildMesh(S.mesh.cells.length,workspace);remember();S.workspace=workspace;S.mesh=mesh;S.layoutVersion=4;S.mode='workspace';renderSettings();drawGrid();gridFeedback(reset?'布局已恢复为默认大范围与均匀分区；保存后生效，标注保留并待复核。':'已采用覆盖首帧位置的默认大范围；请检查未识别轨迹。');scheduleAnalysis();}catch(e){toast(e.message,true);}finally{S.busy=false;}}
function drawGrid(){
 if(!S.mesh)return;const svg=$('grid'),focus=document.activeElement?.getAttribute('data-node');
 const label=S.state.labels[S.current],show=$('showGrid').checked||S.editing;
 let html=show?Mesh.polygons(S.mesh).map((p,i)=>{const center=Mesh.center(p);return `<polygon class="cell ${!S.editing&&valid(label)&&label.region===i?'selected':''}" data-cell="${i}" points="${p.map(p=>p.map(v=>v*1000).join(',')).join(' ')}"/><text x="${center[0]*1000}" y="${center[1]*1000}" dominant-baseline="middle" text-anchor="middle">${i+1}</text>`;}).join(''):'';
 if(show)html+=`<polygon class="workspace-border" points="${S.workspace.map(p=>p.map(v=>v*1000).join(',')).join(' ')}"/>`;
 if($('showOutline').checked&&S.analysisPolygon)html+=`<polygon class="object-outline" points="${S.analysisPolygon.map(p=>p.map(v=>v*1000).join(',')).join(' ')}"/>`;
 if($('showOutline').checked&&S.analysis?.center){const [x,y]=S.analysis.center.map(v=>v*1000);html+=`<path class="object-center" d="M${x-8},${y}h16 M${x},${y-8}v16"/>`;}
 if(S.outlineMode==='draw'&&S.draft.length)html+=`<polyline class="outline-draft" points="${S.draft.map(p=>p.map(v=>v*1000).join(',')).join(' ')}"/>`;
 if(S.editing&&!S.outlineMode){
   const rect=svg.getBoundingClientRect(),rx=7000/Math.max(1,rect.width),ry=7000/Math.max(1,rect.height),points=S.mode==='workspace'?S.workspace:S.mesh.vertices,border=Mesh.boundary(S.mesh);
   points.forEach(([x,y],i)=>{html+=`<g class="node ${S.mode==='workspace'?'workspace':border.has(i)?'':'interior'}" data-node="${i}" transform="translate(${x*1000} ${y*1000})" tabindex="0" role="button" aria-label="${S.mode==='workspace'?'大范围角点':'共享节点'} ${i+1}"><title>拖动或使用方向键微调</title><ellipse class="node-hit" rx="${rx*1.8}" ry="${ry*1.8}"/><ellipse class="node-dot" rx="${rx}" ry="${ry}"/></g>`;});
 }
 svg.innerHTML=html;svg.classList.toggle('drawing',!!S.outlineMode);$('undoGrid').disabled=!S.gridHistory.length||S.busy;
 if(focus!==null&&focus!==undefined)svg.querySelector(`[data-node="${focus}"]`)?.focus({preventScroll:true});
}
function movePoint(index,point){
 point=point.map(v=>Math.max(0,Math.min(1,v)));
 let mesh=Mesh.copy(S.mesh),workspace=Mesh.copy(S.workspace);
 if(S.mode==='workspace'){
   workspace[index]=point;
   const signs=workspace.map((a,i)=>{const b=workspace[(i+1)%4],c=workspace[(i+2)%4];return (b[0]-a[0])*(c[1]-b[1])-(b[1]-a[1])*(c[0]-b[0]);});
   if(signs.some(v=>v<=.00001)||Mesh.area(workspace)<.015){gridFeedback('大范围不能交叉或过小。',true);return false;}
   mesh.vertices=mesh.vertices.map(p=>Mesh.project(workspace,...Mesh.uv(S.workspace,p)));
 }else{
   if(S.layoutVersion>=4&&Mesh.boundary(mesh).has(index))point=Mesh.clampBoundary(workspace,mesh.vertices[index],point);
   if(S.layoutVersion>=4&&!Mesh.contains(workspace,point)&&!Mesh.boundary(mesh).has(index)){gridFeedback('内部节点需要保持在大范围内。',true);return false;}
   mesh.vertices[index]=point;
 }
 if(!Mesh.valid(mesh)){gridFeedback('已限制此次移动：节点不能交叉、重叠或挤压区域。',true);return false;}
 S.mesh=mesh;S.workspace=workspace;S.analysis=null;S.analysisSeq++;S.planningTouched=true;gridFeedback('布局已调整，保存后生效。');drawGrid();return true;
}
$('grid').addEventListener('pointerdown',e=>{const node=e.target.closest('[data-node]');if(!node||!S.editing||S.busy||S.outlineMode)return;const i=+node.dataset.node,b=$('grid').getBoundingClientRect(),p=(S.mode==='workspace'?S.workspace:S.mesh.vertices)[i];drag={i,before:snapshot(),offset:[p[0]-(e.clientX-b.left)/b.width,p[1]-(e.clientY-b.top)/b.height],pointer:e.pointerId};node.focus({preventScroll:true});$('grid').setPointerCapture(e.pointerId);$('grid').classList.add('dragging');e.preventDefault();});
$('grid').addEventListener('pointermove',e=>{if(!drag||drag.pointer!==e.pointerId)return;const b=$('grid').getBoundingClientRect();movePoint(drag.i,[(e.clientX-b.left)/b.width+drag.offset[0],(e.clientY-b.top)/b.height+drag.offset[1]]);});
function endDrag(cancel=false){if(!drag)return;const before=drag.before;drag=null;if(cancel)restore(before);else if(JSON.stringify(snapshot())!==JSON.stringify(before))S.gridHistory.push(before);$('grid').classList.remove('dragging');drawGrid();scheduleAnalysis();}
$('grid').addEventListener('pointerup',()=>endDrag());$('grid').addEventListener('pointercancel',()=>endDrag(true));$('grid').addEventListener('lostpointercapture',()=>endDrag());
$('grid').addEventListener('keydown',e=>{const node=e.target.closest('[data-node]'),dirs={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};if(!node||!S.editing||S.busy||!dirs[e.key])return;e.preventDefault();e.stopPropagation();const i=+node.dataset.node,b=$('grid').getBoundingClientRect(),p=(S.mode==='workspace'?S.workspace:S.mesh.vertices)[i],delta=dirs[e.key],step=e.shiftKey?8:1,before=snapshot();if(movePoint(i,[p[0]+delta[0]*step/b.width,p[1]+delta[1]*step/b.height]))S.gridHistory.push(before);drawGrid();scheduleAnalysis();});
$('modeWorkspace').onclick=()=>{S.mode='workspace';renderSettings();drawGrid();};$('modeRegions').onclick=()=>{S.mode='regions';renderSettings();drawGrid();};
$('undoGrid').onclick=()=>{if(!S.busy&&S.gridHistory.length)restore(S.gridHistory.pop());};
async function regenerate(count){if(!Number.isInteger(count)||count<1||count>64){toast('请输入 1–64 的区域数量',true);return;}if(S.busy)return;S.busy=true;try{const rows=Math.max(1,Math.round(Math.sqrt(count)));$('oddRow').max=rows;$('oddRow').value=Math.min(rows,Math.max(1,Number($('oddRow').value)||1));const mesh=await buildMesh(count);remember();S.mesh=mesh;S.layoutVersion=4;if(count!==S.names.length){S.names=Array.from({length:count},(_,i)=>'区域 '+(i+1));const q=Number($('uniformQuota').value);S.quotas=Array(count).fill(Number.isInteger(q)&&q>=0?q:10);}S.mode='regions';renderSettings();drawGrid();scheduleAnalysis();gridFeedback('已生成分区，拖动节点调整后保存。改变区域数量会让已有标注待复核。');}catch(e){toast(e.message,true);}finally{S.busy=false;}}
$('generateMesh').onclick=()=>regenerate(Number($('regionCount').value));$('resetGrid').onclick=()=>regenerate(S.mesh.cells.length);
$('applyUniform').onclick=()=>{const q=Number($('uniformQuota').value);if(!Number.isInteger(q)||q<0||q>100000)return toast('配额须为 0–100000 的整数',true);remember();S.quotas.fill(q);renderSettings();drawGrid();};
$('distributeTotal').onclick=()=>{const total=Number($('totalQuota').value),n=S.mesh.cells.length;if(!Number.isInteger(total)||total<0||Math.ceil(total/n)>100000)return toast('总目标须为有效的非负整数',true);remember();S.quotas=Array.from({length:n},(_,i)=>Math.floor(total/n)+(i<total%n?1:0));renderSettings();drawGrid();};
$('applyDefault').onclick=()=>useDefault();$('resetLayout').onclick=()=>{if(confirm('恢复当前数据集默认大范围与均匀分区？保留区域数量、配额及标注记录，保存后旧标注将待复核。'))useDefault(true);};
$('saveGrid').onclick=async()=>{if(S.busy||drag)return;S.busy=true;try{const j=await api('/api/layout',{id:S.ds.id,mesh:S.mesh,workspace:S.workspace,names:S.names.map(n=>n.trim()),quotas:S.quotas,camera:S.camera,layout_version:S.layoutVersion,base_revision:S.state.revision});S.state=j.state;resetDraft();S.editing=false;S.gridHistory=[];S.history=[];S.plan=null;refreshRegionFilter();render();scheduleAnalysis();toast('分区与抽样配额已保存');}catch(e){toast(e.message,true);}finally{S.busy=false;}};
$('cancelGrid').onclick=()=>{if(S.busy)return;const changed=S.camera!==S.state.camera;S.editing=false;resetDraft();S.gridHistory=[];$('cameraSelect').value=S.camera;render();if(changed)loadFrame();else scheduleAnalysis();};
$('calibrateBtn').onclick=()=>{if(!S.editing)beginCalibration();else $('calibration').scrollIntoView({behavior:'smooth',block:'nearest'});};
$('cameraSelect').onchange=()=>{if(S.busy){$('cameraSelect').value=S.camera;return;}const camera=$('cameraSelect').value;beginCalibration();S.camera=camera;S.defaultKey='';loadDefaults();loadFrame();};
$('showGrid').onchange=drawGrid;$('showOutline').onchange=drawGrid;
new ResizeObserver(()=>{if(S.editing&&!drag)drawGrid();}).observe($('stage'));

function scheduleAnalysis(){clearTimeout(analysisTimer);S.analysisSeq++;if(S.analysisPolygon)analysisTimer=setTimeout(()=>analyze({polygon:S.analysisPolygon}),200);else if($('autoAnalyze').checked&&S.ready)analysisTimer=setTimeout(()=>analyze(),200);}
async function analyze(options={}){
 if(!S.ds||!S.ready)return;const seq=++S.analysisSeq,context=S.ds.id+':'+S.current+':'+S.camera;
 $('analysisStatus').textContent='正在识别物块轮廓并计算区域占比…';
 try{const j=await api('/api/analyze',{id:S.ds.id,episode:S.current,camera:S.camera,mesh:S.mesh,workspace:S.workspace,color:$('objectColor').value,...options});if(seq!==S.analysisSeq||context!==S.ds.id+':'+S.current+':'+S.camera)return;S.analysis=j;S.analysisPolygon=j.polygon;renderAnalysis();drawGrid();}catch(e){if(seq===S.analysisSeq){S.analysis=null;S.analysisPolygon=null;$('analysisStatus').textContent='分析失败：'+e.message+'；可以手动画轮廓。';$('overlapBars').innerHTML='';$('analysisAdvice').innerHTML='';drawGrid();}}
}
function renderAnalysis(){const a=S.analysis;$('overlapBars').innerHTML='';$('analysisAdvice').innerHTML='';if(!a)return;$('analysisStatus').textContent=a.method+' · '+a.quality;if(!a.polygon)return;
 const rows=a.shares.map((value,i)=>({name:S.names[i]||'区域 '+(i+1),value})).filter(r=>r.value>0).sort((a,b)=>b.value-a.value);if(a.outside>0)rows.push({name:'大范围外',value:a.outside,outside:true});
 $('overlapBars').innerHTML=rows.map(r=>`<div class="share-row ${r.outside?'outside':''}"><span>${esc(r.name)}</span><div class="track"><i style="width:${Math.min(100,r.value)}%"></i></div><b>${r.value.toFixed(1)}%</b></div>`).join('');
 const c=a.center_region,l=a.largest_region;$('analysisAdvice').classList.toggle('ambiguous',a.boundary);
 $('analysisAdvice').innerHTML=`几何中心：<b>${c===null?'贴边或在范围外':esc(S.names[c])}</b>；最大面积：<b>${l===null?'范围外':esc(S.names[l])}</b>。${a.boundary?'属于交界或贴边候选，请核对轮廓后人工确认。':''}${c!==null&&!S.editing?'<br><button id="acceptCenter" class="secondary">确认归入中心所在区</button>':''}`;
 if($('acceptCenter'))$('acceptCenter').onclick=()=>assign(c);
}
$('analyzeBtn').onclick=()=>{S.analysisPolygon=null;analyze({force:true});};$('objectColor').onchange=()=>{S.analysisPolygon=null;analyze({force:true});};$('autoAnalyze').onchange=()=>{if($('autoAnalyze').checked)scheduleAnalysis();};
function outlineMode(mode){S.outlineMode=mode;S.draft=[];$('outlineActions').hidden=!mode;$('finishOutline').hidden=mode!=='draw';$('undoOutline').hidden=mode!=='draw';$('outlineHint').textContent=mode==='draw'?'沿物块外轮廓依次点击顶点，至少 3 点后完成。孔洞无需描绘。':'在物块有颜色的表面点击，避开孔洞和胶带。';drawGrid();}
$('pickObject').onclick=()=>outlineMode('pick');$('drawObject').onclick=()=>outlineMode('draw');$('cancelOutline').onclick=()=>outlineMode(null);$('undoOutline').onclick=()=>{S.draft.pop();drawGrid();};
$('grid').addEventListener('click',e=>{const b=$('grid').getBoundingClientRect(),p=[(e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height];if(S.outlineMode==='draw'){S.draft.push(p);drawGrid();return;}if(S.outlineMode==='pick'){outlineMode(null);analyze({seed:p,force:true});return;}if(!S.editing&&e.target.hasAttribute('data-cell'))assign(+e.target.dataset.cell);});
$('finishOutline').onclick=async()=>{if(S.draft.length<3)return toast('请至少标出 3 个轮廓顶点',true);const context=S.ds.id+':'+S.current+':'+S.camera,polygon=Mesh.copy(S.draft);try{await api('/api/outline',{id:S.ds.id,episode:S.current,camera:S.camera,polygon});if(context!==S.ds.id+':'+S.current+':'+S.camera)return;outlineMode(null);analyze({polygon});toast('人工轮廓已保存');}catch(e){toast(e.message,true);}};
$('clearOutline').onclick=async()=>{try{await api('/api/outline',{id:S.ds.id,episode:S.current,camera:S.camera,polygon:null});S.analysisPolygon=null;outlineMode(null);analyze({force:true});}catch(e){toast(e.message,true);}};
