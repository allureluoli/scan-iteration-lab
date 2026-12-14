import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

const $=id=>document.getElementById(id);
function dispose(object){
  const textures=new Set();
  object?.traverse(o=>{o.geometry?.dispose();[].concat(o.material||[]).forEach(m=>{Object.values(m).forEach(v=>{if(v?.isTexture)textures.add(v);});m.dispose();});});
  textures.forEach(t=>t.dispose());
}

export class AlignedComparison {
  constructor(api,onChange,viewer){
    this.api=api;this.onChange=onChange;this.viewer=viewer;this.requested=false;this.active=false;this.serial=0;this.key='';
    this.exportTasks=new Map();
    $('compare-single').onclick=()=>{this.requested=false;this.onChange();};
    $('compare-aligned').onclick=()=>{if(this.requested)this.key='';this.requested=true;this.onChange();};
    $('aligned-reset').onclick=()=>this.reset();
    ['aligned-wireframe','aligned-texture'].forEach(id=>$(id).onchange=()=>this.materials());
    $('export-aligned').onclick=()=>this.exportModels();
  }
  followSingle(){this.requested=false;}
  update(job,comparison){
    if(this.jobId!==job.id){this.stop();this.jobId=job.id;}
    const current=comparison.views[0];
    const reference=comparison.selected?comparison.views.find(v=>!v.current&&v.revision===comparison.selected):comparison.previous;
    const oldModel=reference?.artifacts.find(a=>a.name==='model.glb'),newModel=current.artifacts.find(a=>a.name==='model.glb');
    $('compare-aligned').disabled=!(oldModel&&newModel);
    $('compare-aligned').title=oldModel&&newModel?'对齐并同步观察两轮模型':'两轮模型都完成后可并排对比';
    const active=!!(this.requested&&oldModel&&newModel);
    if(!active&&this.active)this.pause();
    this.active=active;
    $('aligned-compare').hidden=!active;$('single-preview').hidden=active;
    $('compare-single').classList.toggle('selected',!active);$('compare-aligned').classList.toggle('selected',active);
    this.viewer.setActive(!active);
    if(!active)return;
    this.viewer.load(null,'model','parallel');
    $('preview-label').textContent=`并排对比：第 ${reference.revision} 轮 ↔ 第 ${current.revision} 轮 · 同步视角`;
    const key=`${job.id}:${reference.revision}:${current.revision}:${newModel.bytes||0}`;
    this.pair={key,jobId:job.id,reference:reference.revision,moving:current.revision};
    if(this.key===key)return;
    this.key=key;
    $('aligned-left-title').textContent=`左：第 ${reference.revision} 轮 · ${reference.photo_count} 张（参考）`;
    $('aligned-right-title').textContent=`右：第 ${current.revision} 轮 · ${current.photo_count} 张`;
    $('aligned-left-download').href=oldModel.url;$('aligned-right-download').href=newModel.url;
    this.load(job,reference,current,oldModel,newModel);
  }
  init(){
    if(this.renderers)return;
    this.camera=new THREE.PerspectiveCamera(42,1,.001,10000);this.target=new THREE.Vector3();
    this.renderers=[];this.scenes=[];this.controls=[];this.groups=[];this.maps=new WeakMap();
    ['aligned-left','aligned-right'].forEach(id=>{
      const element=$(id),renderer=new THREE.WebGLRenderer({antialias:true});
      renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));renderer.outputColorSpace=THREE.SRGBColorSpace;
      renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.25;element.append(renderer.domElement);
      const scene=new THREE.Scene();scene.background=new THREE.Color('#0b131e');
      scene.add(new THREE.HemisphereLight(0xe6f4ff,0x4c5a68,2.5));
      [[5,8,6,0xffffff,3],[-5,3,-4,0xb5d1ff,1.5]].forEach(([x,y,z,color,intensity])=>{const l=new THREE.DirectionalLight(color,intensity);l.position.set(x,y,z);scene.add(l);});
      const controls=new OrbitControls(this.camera,renderer.domElement);controls.target=this.target;controls.enableDamping=false;
      this.renderers.push(renderer);this.scenes.push(scene);this.controls.push(controls);
      new ResizeObserver(()=>this.resize()).observe(element);
    });
    this.resize();
  }
  resize(){
    this.renderers?.forEach(r=>{const e=r.domElement.parentElement;r.setSize(Math.max(1,e.clientWidth),Math.max(1,e.clientHeight));});
  }
  animate(){
    cancelAnimationFrame(this.raf);
    const frame=()=>{
      if(!this.active)return;
      if(!document.hidden)this.renderers.forEach((r,i)=>{
        this.camera.aspect=Math.max(1,r.domElement.clientWidth)/Math.max(1,r.domElement.clientHeight);this.camera.updateProjectionMatrix();
        r.render(this.scenes[i],this.camera);
      });
      this.raf=requestAnimationFrame(frame);
    };frame();
  }
  async load(job,reference,current,oldModel,newModel){
    const serial=++this.serial;
    $('aligned-compare').dataset.state='loading';$('alignment-status').textContent='正在读取两轮模型并核验共同机位…';
    this.alignment=null;clearTimeout(this.exportTimer);$('export-aligned').disabled=true;$('aligned-export-links').hidden=true;$('aligned-export-state').textContent='';
    try{
      this.init();this.clearModels();
      const url=`/api/jobs/${job.id}/alignment?reference=${reference.revision}&moving=${current.revision}`;
      const request=this.api(url).catch(e=>({available:false,reason:e.message}));
      const loader=new GLTFLoader().setWithCredentials(true);
      const results=await Promise.allSettled([loader.loadAsync(oldModel.url),loader.loadAsync(newModel.url),request]);
      const objects=results.slice(0,2).map(r=>r.status==='fulfilled'?r.value.scene:null);
      if(serial!==this.serial||!this.active){objects.forEach(dispose);return;}
      if(results.some(r=>r.status==='rejected')){objects.forEach(dispose);throw new Error('两轮模型未能完整载入，请重试');}
      const alignment=results[2].value;
      this.alignment=alignment;
      this.groups=objects.map(object=>{const group=new THREE.Group();group.add(object);return group;});
      if(alignment.available){
        const matrix=new THREE.Matrix4().set(...alignment.moving_to_reference.flat());
        this.groups[1].applyMatrix4(matrix);
        const box=new THREE.Box3().setFromObject(this.groups[0]).union(new THREE.Box3().setFromObject(this.groups[1]));
        const center=box.getCenter(new THREE.Vector3());this.groups.forEach(g=>g.position.sub(center));
        this.radius=Math.max(box.getSize(new THREE.Vector3()).length()/2,.01);
        const q=alignment.quality;
        $('alignment-status').textContent=`已自动对齐 · ${q.common_cameras} 组共同原图机位，${q.inliers} 组内点 · 位置RMSE ${q.rmse.toPrecision(3)}（未标定单位），相对机位跨度 ${(q.relative_rmse*100).toFixed(3)}% · 朝向误差 ${q.median_direction_error_degrees.toFixed(3)}° · 尺度 ${q.scale.toFixed(5)}`;
        $('aligned-compare').dataset.state='aligned';
      }else{
        this.groups.forEach(g=>{const box=new THREE.Box3().setFromObject(g);g.position.sub(box.getCenter(new THREE.Vector3()));});
        this.radius=Math.max(...this.groups.map(g=>new THREE.Box3().setFromObject(g).getSize(new THREE.Vector3()).length()/2),.01);
        $('alignment-status').textContent=`未自动对齐：${alignment.reason}。当前仅分别居中，同步操作不能用于比较位置或尺寸。重新点击“自动对齐 / 并排”可重试。`;
        $('aligned-compare').dataset.state='unaligned';
      }
      $('alignment-report').href=url;
      $('export-aligned').disabled=!alignment.available;
      $('export-aligned').textContent='导出对齐 GLB / OBJ';
      if(alignment.available){const task=this.exportTasks.get(this.pair.key);if(task){this.renderExport(task);this.pollExport(this.pair,task);}}
      else $('aligned-export-state').textContent='自动对齐通过后才能导出对齐模型。';
      this.groups.forEach((g,i)=>{g.traverse(o=>[].concat(o.material||[]).forEach(m=>this.maps.set(m,m.map)));this.scenes[i].add(g);});
      this.materials();this.reset();this.animate();
    }catch(error){
      if(serial!==this.serial)return;
      this.clearModels();this.key='';$('alignment-status').textContent='并排预览失败：'+error.message;$('aligned-compare').dataset.state='error';
    }
  }
  materials(){
    this.groups?.forEach(g=>g.traverse(o=>{if(!o.isMesh)return;[].concat(o.material||[]).forEach(m=>{m.wireframe=$('aligned-wireframe').checked;m.map=$('aligned-texture').checked?this.maps.get(m):null;m.needsUpdate=true;});}));
  }
  async exportModels(){
    if(!this.alignment?.available||!this.active)return;
    const pair={...this.pair};$('export-aligned').disabled=true;$('aligned-export-state').textContent='正在提交后台导出…';
    try{
      const task=await this.api(`/api/jobs/${pair.jobId}/aligned-exports`,{method:'POST',body:JSON.stringify({reference:pair.reference,moving:pair.moving})});
      this.exportTasks.set(pair.key,task);
      if(this.active&&this.pair?.key===pair.key){this.renderExport(task);this.pollExport(pair,task);}
    }catch(error){if(this.active&&this.pair?.key===pair.key){$('aligned-export-state').textContent='导出未开始：'+error.message;$('export-aligned').disabled=false;}}
  }
  renderExport(task){
    $('aligned-export-state').textContent=task.stage+(task.error?'：'+task.error:'');
    $('aligned-export-state').className=task.error?'notice danger':'muted';
    $('export-aligned').disabled=['queued','running'].includes(task.status);
    $('export-aligned').textContent=task.status==='completed'?'获取已导出文件':task.status==='failed'||task.status==='interrupted'?'重新导出':'正在后台导出…';
    const links=$('aligned-export-links');links.textContent='';links.hidden=!task.artifacts.length&&!task.log_url;
    for(const artifact of task.artifacts){const link=document.createElement('a');link.href=artifact.url;link.download=artifact.name;link.textContent=artifact.label;links.append(link);}
    if(task.log_url){const link=document.createElement('a');link.href=task.log_url;link.download='export.log';link.textContent='导出日志';links.append(link);}
  }
  pollExport(pair,task){
    clearTimeout(this.exportTimer);
    if(!['queued','running'].includes(task.status))return;
    this.exportTimer=setTimeout(async()=>{
      if(!this.active||this.pair?.key!==pair.key)return;
      try{const next=await this.api(`/api/jobs/${pair.jobId}/aligned-exports/${task.id}`);this.exportTasks.set(pair.key,next);if(!this.active||this.pair?.key!==pair.key)return;this.renderExport(next);this.pollExport(pair,next);}
      catch(error){if(!this.active||this.pair?.key!==pair.key)return;$('aligned-export-state').textContent='读取导出进度失败：'+error.message;$('export-aligned').disabled=false;}
    },2000);
  }
  reset(){
    if(!this.camera||!this.radius)return;
    const r=this.radius;this.target.set(0,0,0);this.camera.position.set(r*2,r*1.4,r*2);this.camera.near=r/1000;this.camera.far=r*100;
    this.controls.forEach(c=>{c.minDistance=r/100;c.maxDistance=r*100;c.update();});
  }
  clearModels(){this.groups?.forEach((g,i)=>{this.scenes[i].remove(g);dispose(g);});this.groups=[];}
  pause(){++this.serial;clearTimeout(this.exportTimer);cancelAnimationFrame(this.raf);this.clearModels();this.key='';}
  stop(){this.pause();this.requested=false;this.active=false;}
}
