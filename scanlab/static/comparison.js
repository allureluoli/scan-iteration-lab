const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const labels={'model.glb':'模型 GLB','sparse.ply':'稀疏点云','diagnostics.json':'拍摄诊断','report.json':'模型报告'};
const $=id=>document.getElementById(id);

export class RoundComparison {
  constructor(api,onChange){
    this.api=api;this.onChange=onChange;this.selected=null;this.job=null;this.reports=new Map();this.key='';
    $('preview-round').onchange=e=>this.choose(Number(e.target.value));
    $('preview-current').onclick=()=>this.choose(this.job.revision||1);
    $('preview-previous').onclick=()=>{if(this.previous)this.choose(this.previous.revision);};
  }
  followCurrent(){this.selected=null;}
  choose(revision){this.selected=revision===(this.job.revision||1)?null:revision;this.onChange(true);}
  update(job){
    if(this.job?.id!==job.id){this.selected=null;this.key='';}
    this.job=job;
    const current={revision:job.revision||1,photo_count:job.photo_count,status:job.status,current:true,artifacts:job.artifacts,model_report:job.model_report};
    this.views=[current,...[...(job.history||[])].reverse().map(h=>({...h,current:false,artifacts:h.available.filter(name=>name in labels).map(name=>({name,label:labels[name],url:`/api/jobs/${job.id}/files/${encodeURIComponent(name)}?revision=${h.revision}`}))}))];
    this.previous=this.views.find(v=>!v.current&&v.artifacts.some(a=>a.name==='model.glb'));
    const view=this.views.find(v=>v.revision===this.selected)||current;
    view.model_report=view.model_report||this.reports.get(`${job.id}:${view.revision}:report.json`)?.data;
    $('round-comparison').hidden=this.views.length<2;
    const options=this.views.map(v=>`<option value="${v.revision}">第 ${v.revision} 轮 · ${v.photo_count} 张${v.current?'（当前）':'（历史）'}</option>`).join('');
    if($('preview-round').innerHTML!==options)$('preview-round').innerHTML=options;
    $('preview-round').value=String(view.revision);
    $('preview-current').classList.toggle('selected',view.current);
    $('preview-previous').classList.toggle('selected',!view.current&&view.revision===this.previous?.revision);
    $('preview-previous').disabled=!this.previous;
    $('preview-previous').textContent=this.previous?`上一轮 · 第${this.previous.revision}轮`:'没有历史模型';
    $('preview-label').textContent=`正在预览第 ${view.revision} 轮 · ${view.photo_count} 张照片${view.current?'（当前）':'（历史）'}`;
    const model=view.artifacts.find(a=>a.name==='model.glb');
    $('download-preview').hidden=!model;
    if(model){$('download-preview').href=model.url;$('download-preview').textContent=`下载第 ${view.revision} 轮模型`;}
    const old=view.current?this.views.find(v=>!v.current):view;
    const key=[job.id,current.revision,job.status,old?.revision,...job.artifacts.map(a=>`${a.name}:${a.bytes}`)].join(':');
    if(key!==this.key){
      this.key=key;
      if(old){
        $('comparison-stats').textContent='正在读取各轮真实检查报告…';
        Promise.all([this.metrics(old),this.metrics(current)]).then(([before,after])=>{
          if(this.key!==key)return;
          this.renderStats(old,current,before,after);this.onChange(false);
        }).catch(()=>{if(this.key===key){$('comparison-stats').textContent='对比报告暂不可读，仍可切换已有模型；缺失数据不作零值。';this.key='';}});
      }else $('comparison-stats').textContent='追加照片生成新的重建轮次后，可在这里对比。';
    }
    return view;
  }
  async report(view,name){
    const artifact=view.artifacts.find(a=>a.name===name);
    if(!artifact)return null;
    const key=`${this.job.id}:${view.revision}:${name}`;
    const cached=this.reports.get(key);
    if(cached&&cached.bytes===artifact.bytes)return cached.data;
    const data=await this.api(artifact.url);this.reports.set(key,{bytes:artifact.bytes,data});return data;
  }
  async metrics(view){
    const [model,diagnostic]=await Promise.all([this.report(view,'report.json'),this.report(view,'diagnostics.json')]);
    const sum=field=>model?.meshes?.length&&model.meshes.every(m=>Number.isFinite(m[field]))?model.meshes.reduce((n,m)=>n+m[field],0):null;
    return {photos:view.photo_count,registered:diagnostic?.registered??model?.sfm?.registered??null,
      points:diagnostic?.point_count??model?.sfm?.points??null,triangles:sum('triangles'),vertices:sum('vertices'),
      boundaries:sum('boundary_edges'),parts:sum('connected_face_components'),textures:Array.isArray(model?.textures)?model.textures.length:null,
      suggestions:diagnostic?.coverage?.available?diagnostic.coverage.suggestions.length:null};
  }
  renderStats(old,current,before,after){
    const rows=[['photos','照片数量'],['registered','注册相机'],['points','稀疏点'],['triangles','三角面'],['vertices','网格顶点'],['boundaries','开放边界'],['parts','连通部分'],['textures','纹理图'],['suggestions','补拍建议']];
    const format=n=>Number.isFinite(n)?n.toLocaleString():'—';
    $('comparison-stats').innerHTML=`<table class="photo-table comparison-table"><thead><tr><th>检查项</th><th>第 ${old.revision} 轮（历史）</th><th>第 ${current.revision} 轮（当前）</th><th>数量变化</th></tr></thead><tbody>${rows.map(([key,label])=>{const a=before[key],b=after[key],delta=Number.isFinite(a)&&Number.isFinite(b)?b-a:null;return `<tr><td>${esc(label)}</td><td>${format(a)}</td><td>${format(b)}</td><td>${delta===null?'—':delta>0?'+'+format(delta):format(delta)}</td></tr>`;}).join('')}</tbody></table>`;
  }
}
