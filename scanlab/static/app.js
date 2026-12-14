import {AlignedComparison} from './aligned.js?v=alignedexport1';
import {RoundComparison} from './comparison.js?v=alignedexport1';
import {ModelViewer} from './viewer.js?v=alignedexport1';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const states = {queued:'排队中',running:'重建中',completed:'已完成',failed:'失败',cancelled:'已取消',interrupted:'已中断'};
const bytes = n => n == null ? '不可用' : n >= 1024**3 ? `${(n/1024**3).toFixed(1)} GiB` : n >= 1024**2 ? `${(n/1024**2).toFixed(1)} MiB` : `${Math.round(n/1024)} KiB`;
const duration = n => n < 60 ? `${Math.floor(n)}秒` : n < 3600 ? `${Math.floor(n/60)}分${Math.floor(n%60)}秒` : `${Math.floor(n/3600)}时${Math.floor(n%3600/60)}分`;
let selectedRevision = null, uploadTarget = null;
let jobs = [], selected = null, filter = 'all', mode = 'model', logOffset = 0, logging = false, polling = false, loggedIn = false;
const viewer = new ModelViewer($('viewer'), info => {
  if(info.type==='coverage'){$('geometry-info').textContent=`${info.cameras} 个相机 · ${info.sampledPoints} / ${info.points} 个显示点 · 绿色：已注册 · 黄色：建议补拍`;return;}
  $('geometry-info').textContent = `${info.type === 'model' ? `${Math.round(info.triangles).toLocaleString()} 三角面 · ` : ''}${info.vertices.toLocaleString()} 顶点 · 包围盒 ${info.size.map(x => x.toFixed(2)).join(' × ')}`;
});
const comparison=new RoundComparison(api,(resetMode)=>{const job=jobs.find(j=>j.id===selected);if(job){if(resetMode)mode='model';renderJob(job);}});
const aligned=new AlignedComparison(api,()=>{const job=jobs.find(j=>j.id===selected);if(job)renderJob(job);},viewer);
function toast(message) { $('toast').textContent=message; $('toast').hidden=false; clearTimeout(toast.timer); toast.timer=setTimeout(()=>$('toast').hidden=true,4000); }
async function api(path, options={}) {
  const response = await fetch(path, {...options, headers:{'X-ScanLab-Request':'1', ...(options.body && !(options.body instanceof FormData) ? {'Content-Type':'application/json'} : {}), ...options.headers}});
  let data; try {data=await response.json();} catch {data={detail:'服务器响应异常'};}
  if (!response.ok) {
    if (response.status===401 && path!='/api/login') showLogin();
    throw new Error(typeof data.detail==='string' ? data.detail : '请求参数无效');
  }
  return data;
}
function showLogin() {aligned.stop();loggedIn=false;jobs=[];selected=null;logOffset=0;$('logs').textContent='';$('job-list').textContent='';viewer.load(null,'model','logged-out');$('login').hidden=false;$('app').hidden=true;}
async function enter() {loggedIn=true;$('login').hidden=true;$('app').hidden=false;await refresh();}
$('login-form').addEventListener('submit',async e=>{
  e.preventDefault();const button=e.target.querySelector('button');button.disabled=true;$('login-error').textContent='';
  try {await api('/api/login',{method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(e.target)))});e.target.password.value='';await enter();} catch(error){$('login-error').textContent=error.message;} finally{button.disabled=false;}
});
$('logout').onclick=async()=>{try{await api('/api/logout',{method:'POST'});showLogin();}catch(e){toast(e.message);}};
function renderList() {
  $('job-count').textContent=jobs.length;
  const visible=jobs.filter(j=>filter==='all'||(filter==='active'?['queued','running'].includes(j.status):j.status===filter));
  $('job-list').innerHTML=visible.map(j=>`<button class="job-card ${selected===j.id?'selected':''}" data-id="${j.id}"><span class="row"><span class="badge ${j.status}">${states[j.status]||j.status}</span><span>${new Date(j.created*1000).toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'})}</span></span><strong class="job-name">${esc(j.name)}</strong><span class="row"><span>${j.photo_count} 张照片</span><span>${j.settings.quality==='fast'?'快速':j.settings.quality==='high'?'精细':'标准'} · ${j.settings.threads}线程</span></span>${j.status==='running'?`<div class="current-stage">◌ ${esc(j.stages.find(s=>s.status==='running')?.name||'正在准备')}</div>`:''}</button>`).join('');
  $('list-empty').hidden=visible.length>0;$('job-list').hidden=!visible.length;
  $('job-list').querySelectorAll('[data-id]').forEach(el=>el.onclick=()=>select(el.dataset.id));
}
function select(id) {if(selected!==id){logOffset=0;$('logs').textContent='';mode='model';}selected=id;renderList();const job=jobs.find(j=>j.id===id);if(job)renderJob(job);loadLogs();}
function renderJob(job) {
  const round=(job.revision||1);if(selectedRevision!==`${job.id}:${round}`){selectedRevision=`${job.id}:${round}`;logOffset=0;$('logs').textContent='';}
  $('no-selection').hidden=true;$('job-detail').hidden=false;
  $('job-title').textContent=job.name;$('job-state').textContent=states[job.status]||job.status;$('job-state').className=`badge ${job.status}`;
  const elapsed=(job.finished||Date.now()/1000)-(job.started||job.created);
  $('job-meta').textContent=job.imported?`${job.photo_count} 张照片 · Stage 1 实测 · 导入于 ${new Date(job.created*1000).toLocaleString('zh-CN')}`:`${job.photo_count} 张照片 · 第 ${round} 轮 · ${new Date(job.created*1000).toLocaleString('zh-CN')} · ${job.status==='queued'?'等待 Worker':duration(Math.max(0,elapsed))}`;
  $('append-photos').hidden=!job.can_append;
  $('cancel-job').hidden=!['running','queued'].includes(job.status);$('cancel-job').disabled=job.cancel_requested;$('cancel-job').textContent=job.cancel_requested?'正在取消…':'取消任务';
  $('retry-job').hidden=!['failed','cancelled','interrupted'].includes(job.status);
  $('job-error').hidden=!job.error;$('job-error').textContent=job.error||'';
  const done=job.stages.filter(s=>s.status==='done').length, current=job.stages.find(s=>s.status==='running');
  $('stage-count').textContent=`${done} / ${job.stages.length} 阶段完成`;
  $('stage-summary').textContent=current?`${current.name} · 已运行 ${duration(Date.now()/1000-current.started)}${job.resources?.rss?` · 进程内存 ${bytes(job.resources.rss)} · CPU ${job.resources.cpu_percent}%`:''}`:job.status==='completed'?'所有处理阶段已完成，请结合模型检查报告判断质量':job.status==='queued'?'单任务队列中等待执行；已成功的阶段会在重试时保留':'任务已停止，原图和阶段日志保留';
  $('stages').innerHTML=job.stages.map((s,i)=>`<div class="stage ${s.status}" title="${esc(s.status==='done'?`${s.name}完成，用时${duration((s.finished||s.started)-s.started)}`:s.name)}"><span class="number">${s.status==='done'?'✓':String(i+1).padStart(2,'0')}</span>${esc(s.name)}</div>`).join('');
  $('downloads').innerHTML=job.artifacts.map(a=>`<a href="${a.url}" download="${a.name}">↓ ${esc(a.label)}<small>${bytes(a.bytes)}</small></a>`).join('');
  $('previous-results').hidden=!job.history?.length;
  $('history-downloads').innerHTML=(job.history||[]).map(h=>`<span class="muted">第 ${h.revision} 轮 · ${h.photo_count} 张照片</span>${h.downloads.map(a=>`<a href="${a.url}" download>${esc(a.label)}</a>`).join('')}${h.downloads.length?'':'<span class="muted">此轮未生成完整模型</span>'}`).join('');
  const view=comparison.update(job);
  aligned.update(job,comparison);
  const model=view.artifacts.find(a=>a.name==='model.glb'), points=view.artifacts.find(a=>a.name==='sparse.ply');
  const capture=view.artifacts.find(a=>a.name==='diagnostics.json');
  const effective=mode==='coverage'&&capture?'coverage':mode==='model'&&model?'model':points?'points':'model';
  $('show-model').classList.toggle('selected',effective==='model');$('show-points').classList.toggle('selected',effective==='points');
  $('show-model').disabled=!model;$('show-points').disabled=!points;
  $('show-coverage').disabled=!capture;$('show-coverage').classList.toggle('selected',effective==='coverage');
  const chosen=effective==='coverage'?capture:effective==='model'?model:points;
  renderCapture(job,job.artifacts.find(a=>a.name==='diagnostics.json'));
  if(!aligned.active)viewer.load(chosen?.url,effective,`${job.id}:${view.revision}:${effective}:${chosen?.bytes||0}`);
  if(!chosen)$('geometry-info').textContent='模型尚未生成';
  const report=view.model_report, warnings=[];
  if(report){const mesh=report.meshes?.[0];if(mesh?.boundary_edges)warnings.push(`检测到 ${mesh.boundary_edges} 条开放边界，模型并非封闭实体`);if(mesh?.connected_face_components>1)warnings.push(`${mesh.connected_face_components} 个连通部分`);warnings.push('尺寸未标定');if(report.sfm?.warnings)warnings.push(...report.sfm.warnings);if(job.imported)warnings.push('Stage 1 实测成果，包含参考平面');}
  $('model-warnings').hidden=!warnings.length;$('model-warnings').textContent=warnings.join(' · ');
  const photo=job.photo_report;
  if(photo){$('photo-report').innerHTML=`<p class="photo-summary">${photo.count} 张照片 · 原图保留 · ${esc(photo.limitations||'启发式评分，不自动剔除照片')}${photo.warnings.length?' · '+photo.warnings.map(esc).join('；'):''}</p><table class="photo-table"><thead><tr><th>照片</th><th>分辨率</th><th>清晰度评分</th><th>提示</th></tr></thead><tbody>${photo.items.map(x=>`<tr><td>${x.thumbnail?`<img class="photo-thumb" loading="lazy" src="${esc(x.thumbnail)}" alt="照片${x.index}">`:""}${esc(x.name)}</td><td>${x.resolution.join(' × ')}</td><td>${x.blur_score}</td><td>${x.issues.map(esc).join('、')||'—'}</td></tr>`).join('')}</tbody></table>`;}else{$('photo-report').innerHTML='<p class="photo-summary">照片检查阶段完成后显示报告。导入的历史成果可能没有逐张检查数据。</p>';}
}
async function loadLogs(){if(!selected||logging||!loggedIn)return;logging=true;const id=selected,revision=selectedRevision;try{const data=await api(`/api/jobs/${id}/logs?offset=${logOffset}`);if(id===selected&&revision===selectedRevision){logOffset=data.offset;if(data.text){const el=$('logs'),nearBottom=el.scrollHeight-el.scrollTop-el.clientHeight<45;el.textContent=(el.textContent+data.text.replace(/\r/g,'\n')).slice(-120000);if(nearBottom)el.scrollTop=el.scrollHeight;}}}catch(e){console.warn(e.message);}finally{logging=false;}}
async function refresh(){if(!loggedIn||polling)return;polling=true;try{const [items,system]=await Promise.all([api('/api/jobs'),api('/api/system')]);jobs=items;renderList();if(!selected&&jobs.length)select(jobs[0].id);else{const job=jobs.find(j=>j.id===selected);if(job)renderJob(job);}renderSystem(system);await loadLogs();}catch(e){if(loggedIn)toast(e.message);}finally{polling=false;}}
function renderSystem(s){$('cpu-value').textContent=`${s.cpu_percent.toFixed(0)}%`;$('cpu-bar').style.width=`${s.cpu_percent}%`;$('cpu-note').textContent=`${s.cpu_count} 逻辑核心 · 计算任务最多使用4核`;$('memory-value').textContent=`${s.memory_percent.toFixed(0)}%`;$('memory-bar').style.width=`${s.memory_percent}%`;$('memory-note').textContent=`可用 ${bytes(s.memory_available)} / ${bytes(s.memory_total)}`;$('gpu-value').textContent=s.gpu_percent==null?'不可用':`${s.gpu_percent.toFixed(0)}%`;$('gpu-bar').style.width=`${s.gpu_percent||0}%`;$('gpu-note').textContent=`${s.gpu_temperature==null?'温度不可用':s.gpu_temperature.toFixed(0)+'°C'} · 显存 ${bytes(s.gpu_vram_used)} / ${bytes(s.gpu_vram_total)}`;$('disk-value').textContent=bytes(s.disk_free);$('disk-bar').style.width=`${s.disk_used/s.disk_total*100}%`;$('disk-note').textContent=`可用空间 · 总计 ${bytes(s.disk_total)}`;$('worker-dot').classList.toggle('online',s.worker_online);$('worker-state').textContent=s.worker_online?'Worker 在线':'Worker 离线';}
$('refresh').onclick=refresh;
$('filters').querySelectorAll('button').forEach(b=>b.onclick=()=>{filter=b.dataset.filter;$('filters').querySelectorAll('button').forEach(x=>x.classList.toggle('selected',x===b));renderList();});
$('cancel-job').onclick=async()=>{if(!confirm('取消当前任务？已上传照片和成功阶段会保留。'))return;try{await api(`/api/jobs/${selected}/cancel`,{method:'POST'});toast('已提交取消请求');await refresh();}catch(e){toast(e.message);}};
$('retry-job').onclick=async()=>{try{await api(`/api/jobs/${selected}/retry`,{method:'POST'});toast('任务已重新加入队列');await refresh();}catch(e){toast(e.message);}};
$('show-coverage').onclick=()=>{mode='coverage';renderJob(jobs.find(j=>j.id===selected));};
$('show-model').onclick=()=>{mode='model';renderJob(jobs.find(j=>j.id===selected));};$('show-points').onclick=()=>{mode='points';renderJob(jobs.find(j=>j.id===selected));};
function updateViewer(){viewer.apply({wireframe:$('wireframe').checked,texture:$('texture').checked,bounds:$('bounds').checked});}
['wireframe','texture','bounds'].forEach(id=>$(id).onchange=updateViewer);$('reset-view').onclick=()=>viewer.reset();$('fullscreen').onclick=()=>document.fullscreenElement?document.exitFullscreen():$('viewer').requestFullscreen().catch(()=>toast('浏览器不支持全屏'));
let chosenFiles=[];
const normalUploadNotice=$('upload-notice').textContent;
function prepareUpload(target){
  uploadTarget=target;$('dropzone').querySelector('span').textContent=target?'只选择补拍新增照片，已有照片无需重传 · 至少1张':'或点击选择文件 · 建议20–80张多角度照片';chosenFiles=[];$('files').value='';$('file-summary').textContent='';$('upload-error').textContent='';
  $('task-name').required=!target;$('task-name').closest('label').hidden=!!target;
  $('scan-type').closest('.form-grid').hidden=!!target;
  $('upload-title').textContent=target?'追加照片 · '+target.name:'创建新的扫描';
  $('submit-upload').textContent=target?'追加并重新重建 →':'上传并开始重建 →';
  $('upload-notice').textContent=target?`已有 ${target.photo_count} 张照片会直接复用，只需选择新增照片或ZIP（至少1张，合计最多200张）。校验通过后将从头重建，上一轮结果保留。设置沿用原任务。`:normalUploadNotice;
  $('upload-dialog').showModal();
}
function openUpload(){prepareUpload(null);}
$('append-photos').onclick=()=>{const job=jobs.find(j=>j.id===selected);if(job?.can_append)prepareUpload({id:job.id,revision:job.revision||1,name:job.name,photo_count:job.photo_count});};
['new-job','nav-new','empty-new'].forEach(id=>$(id).onclick=openUpload);$('nav-guide').onclick=()=>$('guide-dialog').showModal();$('nav-overview').onclick=()=>window.scrollTo({top:0,behavior:'smooth'});
document.querySelectorAll('.close-dialog').forEach(b=>b.onclick=()=>b.closest('dialog').close());
function pickFiles(files){chosenFiles=[...files];$('file-summary').textContent=chosenFiles.length?`${chosenFiles.length} 个文件 · ${bytes(chosenFiles.reduce((n,f)=>n+f.size,0))} · ${chosenFiles.slice(0,3).map(f=>f.name).join('、')}${chosenFiles.length>3?' …':''}`:'';}
$('files').onchange=e=>pickFiles(e.target.files);
['dragenter','dragover'].forEach(event=>$('dropzone').addEventListener(event,e=>{e.preventDefault();$('dropzone').classList.add('dragover');}));['dragleave','drop'].forEach(event=>$('dropzone').addEventListener(event,e=>{e.preventDefault();$('dropzone').classList.remove('dragover');if(event==='drop')pickFiles(e.dataTransfer.files);}));
$('upload-form').onsubmit=e=>{
  e.preventDefault();if(!chosenFiles.length){$('upload-error').textContent='请先选择照片或 ZIP';return;}
  if(chosenFiles.reduce((n,f)=>n+f.size,0)>1024**3){$('upload-error').textContent='单次上传不能超过 1GiB';return;}
  const target=uploadTarget;const form=new FormData();if(target){form.append('base_revision',String(target.revision));}else{form.append('name',$('task-name').value);form.append('settings',JSON.stringify({scan_type:$('scan-type').value,capture_mode:$('capture-mode').value,quality:$('quality').value,threads:Number($('threads').value),max_image_size:Number($('image-size').value)}));}chosenFiles.forEach(f=>form.append('files',f));
  $('submit-upload').disabled=true;$('upload-error').textContent='';$('upload-progress').hidden=false;
  const xhr=new XMLHttpRequest();xhr.open('POST',target?`/api/jobs/${target.id}/photos`:'/api/jobs');xhr.setRequestHeader('X-ScanLab-Request','1');
  xhr.upload.onprogress=event=>{if(event.lengthComputable){const n=event.loaded/event.total*100;$('upload-progress').querySelector('progress').value=n;$('upload-progress').querySelector('span').textContent=n>=100?'正在检查文件…':`上传 ${n.toFixed(0)}%`;}};
  const finish=()=>{$('submit-upload').disabled=false;$('upload-progress').hidden=true;};
  xhr.onload=async()=>{finish();let data;try{data=JSON.parse(xhr.responseText);}catch{data={detail:'服务器响应异常'};}if(xhr.status===(target?202:201)){$('upload-dialog').close();selected=data.id;logOffset=0;$('logs').textContent='';chosenFiles=[];$('files').value='';$('file-summary').textContent='';$('task-name').value='';toast(target?'新增照片已合并，原任务重新进入队列':'照片已入队，开始后台重建');await refresh();}else{$('upload-error').textContent=typeof data.detail==='string'?data.detail:'上传参数无效';if(xhr.status===401)showLogin();}};
  xhr.onerror=()=>{finish();$('upload-error').textContent='网络连接失败，请检查服务器后重试';};xhr.send(form);
};
setInterval(refresh,3000);
api('/api/session').then(enter).catch(showLogin);

const captureCache=new Map();
async function renderCapture(job, artifact){
  const el=$('capture-report');
  if(!artifact){el.dataset.key='';el.innerHTML='<p class="muted">相机定位完成后生成报告。历史任务需补算诊断，未生成报告不代表覆盖完整。</p>';return;}
  const key=job.id+':'+(job.revision||1)+':'+artifact.bytes;
  if(el.dataset.key===key)return;
  try{
    if(!captureCache.has(key))captureCache.set(key,api(artifact.url));
    const r=await captureCache.get(key);if(selected!==job.id||selectedRevision!==`${job.id}:${job.revision||1}`||!loggedIn)return;
    el.dataset.key=key;
    const c=r.coverage;
    el.innerHTML=`<div class="capture-stats"><b>${r.registered} / ${r.input} 张已注册</b><span>${r.unregistered.length} 张未进入主模型</span><span>${r.weak_point_count} / ${r.point_count} 个弱证据点</span></div>
      <p class="notice">${esc(c.reason)} ${esc(c.scope)} ${c.available?'置信程度：中（经验建议）。':''}</p>
      <p>${esc(c.advice||'可查看绿色相机位置，暂不生成方向建议。')}${c.available?' 最大机位间隔 '+c.max_gap_degrees+'°。':''}</p>
      <div class="capture-suggestions">${c.suggestions.map(p=>`<button class="secondary" data-suggestion="${p.id}"><b>补拍 ${p.id}</b><span>在 ${esc(p.between[0])} 与 ${esc(p.between[1])} 之间</span><small>${esc(p.reason)}</small></button>`).join('')}</div>
      ${r.unregistered.length?`<h4>未注册照片（保留原图）</h4><div class="unregistered">${r.unregistered.map(p=>`<article><img class="photo-thumb" loading="lazy" src="${esc(p.thumbnail)}" alt="${esc(p.name)}"><div><b>${esc(p.name)}</b><p>${esc(p.reason)}</p><small>${p.features} 特征 · ${p.verified_neighbours} 个已验证匹配邻居 · ${p.registered_neighbours} 个主模型邻居</small></div></article>`).join('')}</div>`:'<p class="muted">全部照片进入主模型；不代表每个表面都已拍到。</p>'}
      <details><summary>逐张注册与匹配依据</summary><table class="photo-table"><thead><tr><th>照片</th><th>注册</th><th>特征</th><th>匹配邻居 / 主模型邻居</th></tr></thead><tbody>${r.photos.map(p=>`<tr><td>${esc(p.name)}</td><td>${p.registered?'已注册':'未注册'}</td><td>${p.features}</td><td>${p.verified_neighbours} / ${p.registered_neighbours}</td></tr>`).join('')}</tbody></table></details>
      <p class="muted">${esc(r.weak_point_rule)} ${r.limitations.map(esc).join(' ')}</p>`;
    el.querySelectorAll('[data-suggestion]').forEach(b=>b.onclick=async()=>{aligned.followSingle();comparison.followCurrent();mode='coverage';renderJob(job);await viewer.load(artifact.url,'coverage',`${job.id}:${job.revision||1}:coverage:${artifact.bytes}`);setTimeout(()=>{if(selected===job.id&&mode==='coverage')viewer.focusSuggestion(Number(b.dataset.suggestion));},200);$('viewer').scrollIntoView({behavior:'smooth',block:'center'});});
  }catch(e){captureCache.delete(key);if(selected===job.id)el.textContent='诊断报告读取失败：'+e.message;}
}
