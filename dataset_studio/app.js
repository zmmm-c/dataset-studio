'use strict';
const $=id=>document.getElementById(id);
const S={catalog:[],ds:null,episodes:[],state:null,current:null,token:'',editing:false,nodes:[],gridHistory:[],names:[],camera:'',busy:false,ready:false,history:[],imageSeq:0,plan:null,job:null};
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let toastTimer,imageURL;
function toast(message,error=false){$('toast').textContent=message;$('toast').className='visible'+(error?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').className='',error?8000:2600);}
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Studio-Token':S.token},body:JSON.stringify(body)}:{});const j=await r.json();if(!r.ok)throw Error(j.error||'请求失败');return j;}
function valid(l){return l&&l.revision===S.state.revision;}
function regionName(l){return !l?'未分类':!valid(l)?'待复核':l.region<0?'暂不纳入':S.state.names[l.region];}
function showLoadErrors(errors){const box=$('loadErrors');if(!box)return;box.hidden=!errors?.length;box.innerHTML=errors?.length?`<b>${errors.length} 个目录无法加载</b><ul>${errors.slice(0,20).map(x=>`<li><code>${esc(x.path)}</code><br>${esc(x.error)}</li>`).join('')}</ul>${errors.length>20?`<small>仅显示前 20 项</small>`:''}`:'';}
function refreshRegionFilter(){const previous=$('filter').value;$('filter').innerHTML='<option value="all">全部轨迹</option><option value="pending">未分类 / 待复核</option><option value="done">已确认分类</option><option value="excluded">暂不纳入</option>'+S.state.names.map((n,i)=>`<option value="${i}">${i+1} · ${esc(n)}</option>`).join('');if([...$('filter').options].some(o=>o.value===previous))$('filter').value=previous;}
function counts(){const c=Array(9).fill(0);let excluded=0,review=0;for(const l of Object.values(S.state.labels)){if(!valid(l)){review++;continue;}if(l.region>=0)c[l.region]++;else excluded++;}return {c,excluded,review};}
function drawCatalog(){const featured=S.catalog.filter(d=>d.featured);const others=S.catalog.filter(d=>!d.featured);$('datasetCount').textContent=featured.length;$('otherCount').textContent=`(${others.length})`;
 const btn=(d,i,other)=>`<button class="dataset-btn ${S.ds?.id===d.id?'active':''} ${other?'other':''}" data-dataset="${d.id}" title="${esc(d.root)}">${other?'':`<span class="dataset-icon">${['◉','▯','△','▦','⬟'][i]||'▦'}</span>`}<span><b>${esc(d.title)}</b><small>${d.count} 条轨迹 · ${d.cameras.length} 个视角</small></span></button>`;
 $('datasets').innerHTML=featured.map((d,i)=>btn(d,i,false)).join('');$('others').innerHTML=others.map((d,i)=>btn(d,i,true)).join('');document.querySelectorAll('[data-dataset]').forEach(b=>b.onclick=()=>loadDataset(b.dataset.dataset));}
async function loadDataset(id){if(S.busy)return;if(S.editing&&!confirm('当前网格调整尚未保存。放弃调整并切换数据集？'))return;S.busy=true;try{const j=await api('/api/dataset?id='+id);S.ds=j.dataset;S.episodes=j.episodes;S.state=j.state;S.history=[];S.editing=false;S.camera=S.state.camera;S.nodes=stateNodes();S.names=[...S.state.names];S.plan=null;
 $('cameraSelect').innerHTML=S.ds.cameras.map(k=>`<option value="${esc(k)}">${esc(k.replace('observation.images.',''))}</option>`).join('');$('cameraSelect').value=S.camera;
 refreshRegionFilter();$('search').value='';
 const saved=Number(localStorage.getItem('studio-episode-'+id));S.current=S.episodes.some(e=>e.id===saved)?saved:S.episodes[0].id;localStorage.setItem('studio-dataset',id);drawCatalog();render();await loadFrame();if(!S.state.calibrated)beginCalibration();}catch(e){toast(e.message,true);}finally{S.busy=false;}}
function render(){if(!S.ds)return;const {c,excluded,review}=counts();const assigned=c.reduce((a,b)=>a+b,0);const eligible=c.reduce((a,b)=>a+Math.min(10,b),0);const d=S.catalog.find(d=>d.id===S.ds.id);$('taskTitle').textContent=d?.title||S.ds.name;$('sourceName').textContent=S.ds.name;$('sourceName').title=S.ds.root;$('classified').textContent=assigned;$('total').textContent=` / ${S.episodes.length}`;$('remaining').textContent=`${S.episodes.length-assigned-excluded} 条待处理 · ${excluded} 条暂不纳入`;$('eligible').textContent=eligible;$('fullRegions').textContent=c.filter(x=>x>=10).length;$('coverageText').textContent=Math.round(eligible/90*100)+'%';$('coverageBar').style.width=(eligible/90*100)+'%';
 $('notice').hidden=S.state.calibrated&&!review;$('notice').textContent=!S.state.calibrated?'先确认操作区域：拖动 16 个节点调整网格，再点击「保存网格与名称」。':`网格或相机已调整，${review} 条旧标注需要逐条复核，复核前不会参与抽样。`;
 const label=S.state.labels[S.current];$('currentLabel').textContent=regionName(label);$('episodeTitle').textContent='#'+String(S.current).padStart(3,'0');$('jumpInput').value=S.current;$('episodePosition').textContent=`${S.episodes.findIndex(e=>e.id===S.current)+1} / ${S.episodes.length}`;
 $('regionCards').innerHTML=c.map((n,i)=>`<div class="region-card ${n>=10?'full':''} ${valid(label)&&label.region===i?'current':''}"><button class="region-assign" data-region="${i}" title="将当前轨迹归到 ${esc(S.state.names[i])}"><small><span class="key">${i+1}</span> ${esc(S.state.names[i])}</small><strong>${n}</strong><em> / 10</em></button><button class="region-view" data-view="${i}">查看轨迹 ↗</button></div>`).join('');document.querySelectorAll('[data-region]').forEach(b=>b.onclick=()=>assign(+b.dataset.region));document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{$('filter').value=b.dataset.view;renderEpisodes();$('episodeList').scrollIntoView({behavior:'smooth',block:'nearest'});});
 $('calibration').hidden=!S.editing;$('calibrateBtn').textContent=S.editing?'正在校准…':'校准九宫格';$('undoBtn').disabled=!S.history.length||S.editing;renderEpisodes();drawGrid();}
function visibleEpisodes(){const f=$('filter').value,query=$('search').value.trim();return S.episodes.filter(e=>{const l=S.state.labels[e.id];if(query&&!String(e.id).includes(query))return false;if(f==='pending')return !valid(l);if(f==='done')return valid(l)&&l.region>=0;if(f==='excluded')return valid(l)&&l.region<0;if(f!=='all')return valid(l)&&l.region===Number(f);return true;});}
function renderEpisodes(){if(!S.ds)return;const eps=visibleEpisodes();$('filterCount').textContent=`${eps.length} 条`;$('episodeList').innerHTML=eps.length?eps.map(e=>{const l=S.state.labels[e.id];return `<button class="episode-chip ${e.id===S.current?'active':''} ${valid(l)?'done':l?'review':''}" data-episode="${e.id}" title="${e.length} 帧 · ${e.duration} 秒"><b>#${String(e.id).padStart(3,'0')}</b><small>${esc(regionName(l))}</small></button>`;}).join(''):'<p class="muted">没有符合当前筛选条件的轨迹。</p>';document.querySelectorAll('[data-episode]').forEach(b=>b.onclick=()=>go(+b.dataset.episode));}
async function loadFrame(){const seq=++S.imageSeq;S.ready=false;$('imageMessage').hidden=false;$('imageMessage').textContent='正在读取这条轨迹的俯视首帧…';$('grid').style.visibility='hidden';try{const q=new URLSearchParams({id:S.ds.id,episode:S.current,camera:S.camera});const r=await fetch('/api/frame?'+q);if(!r.ok){const j=await r.json();throw Error(j.error);}const blob=await r.blob();if(seq!==S.imageSeq)return;const next=URL.createObjectURL(blob);const img=new Image();await new Promise((resolve,reject)=>{img.onload=resolve;img.onerror=reject;img.src=next;});if(seq!==S.imageSeq){URL.revokeObjectURL(next);return;}if(imageURL)URL.revokeObjectURL(imageURL);imageURL=next;$('frame').src=next;$('stage').style.aspectRatio=`${img.naturalWidth}/${img.naturalHeight}`;S.ready=true;$('imageMessage').hidden=true;$('grid').style.visibility='visible';drawGrid();}catch(e){if(seq!==S.imageSeq)return;$('imageMessage').textContent='首帧加载失败：'+e.message+'。可切换相机或轨迹后重试。';toast('首帧读取失败，已禁止误标该轨迹',true);}}
async function go(ep){if(S.busy||!S.episodes.some(e=>e.id===ep))return;S.current=ep;localStorage.setItem('studio-episode-'+S.ds.id,ep);render();await loadFrame();}
function navigate(delta){const eps=visibleEpisodes();let i=eps.findIndex(e=>e.id===S.current);if(i<0)i=delta>0?-1:eps.length;const target=eps[i+delta];if(target)go(target.id);}
async function assign(region){if(!S.ds||S.busy||S.editing||!S.ready)return;if(!S.state.calibrated){toast('请先保存九宫格边界',true);return;}S.busy=true;const ep=S.current;try{$('saveStatus').textContent='正在保存…';const j=await api('/api/label',{id:S.ds.id,episode:ep,region});S.history.push({episode:ep,before:j.before});S.state=j.state;S.plan=null;render();$('saveStatus').textContent='✓ 标注已保存到本机';S.busy=false;if($('autoNext').checked&&region!==null){const index=S.episodes.findIndex(e=>e.id===ep);const next=[...S.episodes.slice(index+1),...S.episodes.slice(0,index)].find(e=>!valid(S.state.labels[e.id]));if(next)await go(next.id);else toast('全部轨迹已处理，可预览抽样结果');}}catch(e){toast(e.message,true);$('saveStatus').textContent='保存失败，请重试';}finally{S.busy=false;}}
async function undo(){if(!S.history.length||S.busy||S.editing)return;const last=S.history[S.history.length-1];S.busy=true;try{const j=await api('/api/label',{id:S.ds.id,episode:last.episode,region:last.before?.region??null,revision:last.before?.revision??null});S.history.pop();S.state=j.state;S.plan=null;S.busy=false;await go(last.episode);toast('已撤销上一条标注');}catch(e){toast(e.message,true);}finally{S.busy=false;}}
function stateNodes(){return structuredClone(S.state.nodes||GridGeometry.fromCorners(S.state.corners));}
function gridFeedback(message,invalid=false){$('gridFeedback').textContent=message;$('gridFeedback').classList.toggle('invalid',invalid);}
function drawGrid(){
 if(!S.ds)return;
 const svg=$('grid'),focus=document.activeElement?.getAttribute('data-node');
 svg.style.display=$('showGrid').checked||S.editing?'':'none';
 const l=S.state.labels[S.current];
 let html=GridGeometry.cells(S.nodes).map((cell,i)=>{
   const points=cell.map(p=>p.map(v=>v*1000).join(',')).join(' ');
   const center=[0,1].map(k=>cell.reduce((s,p)=>s+p[k],0)*250);
   return `<polygon class="cell ${valid(l)&&l.region===i?'selected':''}" data-cell="${i}" points="${points}"/><text x="${center[0]}" y="${center[1]}" dominant-baseline="middle" text-anchor="middle">${i+1}</text>`;
 }).join('');
 if(S.editing){
   const rect=svg.getBoundingClientRect(),rx=8000/Math.max(1,rect.width),ry=8000/Math.max(1,rect.height);
   S.nodes.forEach((row,r)=>row.forEach(([x,y],c)=>{
     const inside=r>0&&r<3&&c>0&&c<3;
     html+=`<g class="node ${inside?'interior':''}" data-node="${r*4+c}" transform="translate(${x*1000} ${y*1000})" tabindex="0" role="button" aria-label="第 ${r+1} 行第 ${c+1} 列节点，可拖动或用方向键微调"><title>第 ${r+1} 行，第 ${c+1} 列 · 拖动调整</title><ellipse class="node-hit" rx="${rx*1.8}" ry="${ry*1.8}"/><ellipse class="node-dot" rx="${rx}" ry="${ry}"/></g>`;
   }));
 }
 svg.innerHTML=html;
 $('undoGrid').disabled=!S.gridHistory.length||S.busy;
 if(focus!==null&&focus!==undefined)svg.querySelector(`[data-node="${focus}"]`)?.focus({preventScroll:true});
}
function beginCalibration(){if(!S.ds||S.busy&&S.editing)return;S.editing=true;S.nodes=stateNodes();S.gridHistory=[];S.names=[...S.state.names];$('regionNames').innerHTML=S.names.map((n,i)=>`<input aria-label="区域 ${i+1} 名称" maxlength="20" value="${esc(n)}">`).join('');gridFeedback('拖动交点可实时调整相邻格子，保存后生效。');render();}
function rememberGrid(nodes){S.gridHistory.push(structuredClone(nodes));if(S.gridHistory.length>100)S.gridHistory.shift();}
function moveNode(index,point){
 const next=structuredClone(S.nodes);next[Math.floor(index/4)][index%4]=point.map(v=>Math.max(0,Math.min(1,v)));
 if(!GridGeometry.isValid(next)){gridFeedback('已限制此次移动：节点不能越过相邻边界或挤压格子。',true);return false;}
 S.nodes=next;gridFeedback('网格已调整，点击「保存网格与名称」保留。');drawGrid();return true;
}
let drag=null;
$('grid').addEventListener('pointerdown',e=>{
 const node=e.target.closest('[data-node]');if(!S.editing||S.busy||!node)return;
 const index=Number(node.dataset.node),b=$('grid').getBoundingClientRect(),p=S.nodes[Math.floor(index/4)][index%4];
 drag={index,before:structuredClone(S.nodes),offset:[p[0]-(e.clientX-b.left)/b.width,p[1]-(e.clientY-b.top)/b.height],pointer:e.pointerId};
 node.focus({preventScroll:true});$('grid').setPointerCapture(e.pointerId);$('grid').classList.add('dragging');e.preventDefault();
});
$('grid').addEventListener('pointermove',e=>{if(!drag||drag.pointer!==e.pointerId)return;const b=$('grid').getBoundingClientRect();moveNode(drag.index,[(e.clientX-b.left)/b.width+drag.offset[0],(e.clientY-b.top)/b.height+drag.offset[1]]);});
function endDrag(cancel=false){if(!drag)return;if(cancel)S.nodes=drag.before;else if(JSON.stringify(S.nodes)!==JSON.stringify(drag.before))rememberGrid(drag.before);drag=null;$('grid').classList.remove('dragging');drawGrid();}
$('grid').addEventListener('pointerup',()=>endDrag());$('grid').addEventListener('pointercancel',()=>endDrag(true));$('grid').addEventListener('lostpointercapture',()=>endDrag());
$('grid').addEventListener('click',e=>{if(!S.editing&&e.target.hasAttribute('data-cell'))assign(+e.target.dataset.cell);});
$('grid').addEventListener('keydown',e=>{
 const node=e.target.closest('[data-node]'),directions={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
 if(!S.editing||S.busy||!node||!directions[e.key])return;e.preventDefault();e.stopPropagation();
 const index=Number(node.dataset.node),p=S.nodes[Math.floor(index/4)][index%4],b=$('grid').getBoundingClientRect(),delta=directions[e.key],step=e.shiftKey?8:1,before=structuredClone(S.nodes);
 if(moveNode(index,[p[0]+delta[0]*step/b.width,p[1]+delta[1]*step/b.height])){rememberGrid(before);drawGrid();}
});
$('undoGrid').onclick=()=>{if(!S.editing||S.busy||!S.gridHistory.length)return;S.nodes=S.gridHistory.pop();gridFeedback('已撤销上一次节点调整。');drawGrid();};
$('resetGrid').onclick=()=>{
 if(!S.editing||S.busy)return;const next=GridGeometry.fromCorners(GridGeometry.corners(S.nodes));
 if(!GridGeometry.isValid(next)){gridFeedback('当前四角无法构成有效的等分网格，请先调整四角。',true);return;}
 if(JSON.stringify(next)!==JSON.stringify(S.nodes))rememberGrid(S.nodes);S.nodes=next;gridFeedback('已按当前四角重新等分；可撤销或继续拖动节点。');drawGrid();
};
$('saveGrid').onclick=async()=>{if(S.busy||drag)return;S.busy=true;try{const names=[...$('regionNames').querySelectorAll('input')].map(x=>x.value.trim());const j=await api('/api/layout',{id:S.ds.id,camera:S.camera,nodes:S.nodes,corners:GridGeometry.corners(S.nodes),names});S.state=j.state;S.nodes=stateNodes();S.names=names;S.editing=false;S.history=[];S.plan=null;refreshRegionFilter();render();toast('网格和区域名称已保存');}catch(e){toast(e.message,true);}finally{S.busy=false;}};
$('cancelGrid').onclick=()=>{if(S.busy)return;S.editing=false;S.nodes=stateNodes();S.gridHistory=[];const changed=S.camera!==S.state.camera;S.camera=S.state.camera;$('cameraSelect').value=S.camera;render();if(changed)loadFrame();};
$('calibrateBtn').onclick=()=>{if(S.editing)toast('拖动任意交点调整格子大小，再保存');else beginCalibration();};$('cameraSelect').onchange=()=>{S.camera=$('cameraSelect').value;beginCalibration();loadFrame();};$('showGrid').onchange=drawGrid;
new ResizeObserver(()=>{if(S.editing&&!drag)drawGrid();}).observe($('stage'));
$('prevBtn').onclick=()=>navigate(-1);$('nextBtn').onclick=()=>navigate(1);$('jumpBtn').onclick=()=>{const ep=Number($('jumpInput').value);if(S.episodes.some(e=>e.id===ep))go(ep);else toast('此轨迹编号不存在',true);};$('undoBtn').onclick=undo;$('clearBtn').onclick=()=>assign(null);$('excludeBtn').onclick=()=>assign(-1);$('filter').onchange=renderEpisodes;$('search').oninput=renderEpisodes;
document.addEventListener('keydown',e=>{if(document.querySelector('dialog[open]')||e.target.matches('input,select,textarea')||S.editing)return;if(/^[1-9]$/.test(e.key)){e.preventDefault();assign(+e.key-1);}if(e.key==='ArrowRight'){e.preventDefault();navigate(1);}if(e.key==='ArrowLeft'){e.preventDefault();navigate(-1);}if(e.key.toLowerCase()==='z'&&(e.ctrlKey||e.metaKey)){e.preventDefault();undo();}});
$('loadBtn').onclick=()=>{$('loadDialog').showModal();};document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>$(b.dataset.close).close());
 $('loadForm').onsubmit=async e=>{e.preventDefault();$('loadSubmit').disabled=true;try{const j=await api('/api/load',{path:$('loadPath').value});S.catalog=j.datasets;drawCatalog();showLoadErrors(j.errors);toast(j.errors.length?`扫描完成；${j.errors.length} 个目录不符合格式`:'已加载，左侧可以切换数据集');}catch(e){toast(e.message,true);}finally{$('loadSubmit').disabled=false;}};
$('backupBtn').onclick=()=>{if(!S.ds)return;const blob=new Blob([JSON.stringify(S.state,null,2)],{type:'application/json'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=S.ds.name+'_annotations.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);};
$('exportBtn').onclick=()=>{if(!S.ds||S.editing){toast('请先保存网格调整',true);return;}$('exportDialog').showModal();if(!S.job){$('exportName').value=S.ds.name+'_balanced_90';preview();}};
async function preview(){if(!S.ds||S.job)return;S.plan=null;$('generateBtn').disabled=true;$('previewBtn').disabled=true;try{const j=await api('/api/preview',{id:S.ds.id,seed:Number($('seed').value)});S.plan=j;$('exportPreview').innerHTML=j.regions.map(r=>`<div class="preview-row"><b>${r.region+1} · ${esc(r.name)} (${r.episodes.length}/${r.available})</b><span>${r.episodes.length?r.episodes.map(x=>'#'+String(x).padStart(3,'0')).join(' · '):'尚无轨迹，不补足'}</span></div>`).join('')+`<div class="export-total">合计 <b>${j.total}</b> 条 · ${j.regions.filter(r=>r.episodes.length<10).length} 个区域不足 10 条</div>`;$('generateBtn').disabled=!j.total;}catch(e){toast(e.message,true);$('exportPreview').textContent=e.message;}finally{$('previewBtn').disabled=false;}}
$('previewBtn').onclick=preview;$('seed').oninput=()=>{S.plan=null;$('generateBtn').disabled=true;$('exportPreview').textContent='随机种子已改变，请重新预览。';};
$('generateBtn').onclick=async()=>{if(!S.plan||S.job)return;try{$('generateBtn').disabled=true;const j=await api('/api/export',{id:S.ds.id,plan_id:S.plan.plan_id,parent:$('exportParent').value,name:$('exportName').value});S.job=j.id;localStorage.setItem('studio-job',j.id);$('previewBtn').disabled=true;$('jobStatus').hidden=false;pollJob();}catch(e){toast(e.message,true);$('generateBtn').disabled=false;}};
async function pollJob(){try{const j=await api('/api/job?id='+S.job);$('jobStatus').hidden=false;$('jobProgress').style.width=j.progress+'%';$('jobMessage').textContent=j.status==='done'?`已保存 ${j.result.episodes} 条完整轨迹：${j.result.path}`:j.status==='error'?`导出失败：${j.error}`:j.message;if(j.status==='running'){setTimeout(pollJob,1000);return;}S.job=null;localStorage.removeItem('studio-job');$('previewBtn').disabled=false;$('generateBtn').disabled=false;toast(j.status==='done'?'数据集生成完成':'导出失败，请查看提示',j.status==='error');}catch(e){S.job=null;localStorage.removeItem('studio-job');toast('无法读取导出进度：'+e.message,true);}}
(async()=>{try{const j=await api('/api/bootstrap');S.token=j.token;S.catalog=j.datasets;showLoadErrors(j.errors);$('loadPath').value=j.root;$('exportParent').value=j.root;drawCatalog();const last=localStorage.getItem('studio-dataset');if(S.catalog.length)await loadDataset(S.catalog.some(d=>d.id===last)?last:S.catalog[0].id);else toast('未发现数据集，请点击加载本地数据集',true);const job=localStorage.getItem('studio-job');if(job){S.job=job;pollJob();}}catch(e){toast(e.message,true);}})();
