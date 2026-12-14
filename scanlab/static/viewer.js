import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {PLYLoader} from 'three/addons/loaders/PLYLoader.js';

export class ModelViewer {
  constructor(element, onInfo) {
    this.element = element;
    this.onInfo = onInfo;
    this.message = document.getElementById('viewer-message');
    this.serial = 0;
    this.key = '';
    this.model = null;
    this.settings = {wireframe: false, texture: true, bounds: false};
    this.active = true;
  }
  init() {
    if (this.renderer) return;
    this.renderer = new THREE.WebGLRenderer({antialias: true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.25;
    this.element.prepend(this.renderer.domElement);
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#0b131e');
    this.camera = new THREE.PerspectiveCamera(42, 1, .001, 100000);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.scene.add(new THREE.HemisphereLight(0xe6f4ff, 0x4c5a68, 2.5));
    const light = new THREE.DirectionalLight(0xffffff, 3);
    light.position.set(5, 8, 6);
    this.scene.add(light);
    const fill = new THREE.DirectionalLight(0xb5d1ff, 1.5);
    fill.position.set(-5, 3, -4);
    this.scene.add(fill);
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(this.element);
    this.renderer.setAnimationLoop(() => {
      if (!this.active || document.hidden) return;
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    });
    this.resize();
  }
  setActive(active) {this.active=active;}
  resize() {
    if (!this.renderer) return;
    const w = Math.max(1, this.element.clientWidth), h = Math.max(1, this.element.clientHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }
  clear() {
    this.suggestionPositions = null;
    if (this.model) {
      this.scene.remove(this.model);
      const textures = new Set();
      this.model.traverse(object => {
        object.geometry?.dispose();
        for (const mat of [].concat(object.material || [])) {
          for (const value of Object.values(mat)) if (value?.isTexture) textures.add(value);
          mat.dispose();
        }
      });
      textures.forEach(texture => texture.dispose());
    }
    if (this.boxHelper) {
      this.scene.remove(this.boxHelper);
      this.boxHelper.geometry.dispose();
      this.boxHelper.material.dispose();
    }
    this.model = this.boxHelper = null;
  }
  async load(url, type, key) {
    if (key === this.key) return;
    this.key = key;
    const serial = ++this.serial;
    this.message.hidden = false;
    this.message.textContent = url ? '正在载入真实重建数据…' : '等待重建产物';
    if (!url) { if (this.renderer) this.clear(); return; }
    try {
      this.init();
      this.clear();
      let object;
      const progress = e => {
        if (serial === this.serial && e.lengthComputable) this.message.textContent = `正在载入 ${Math.round(e.loaded / e.total * 100)}%`;
      };
      if (type === 'coverage') {
        const response = await fetch(url);
        if (!response.ok) throw new Error('覆盖报告读取失败');
        const report = await response.json();
        if (serial !== this.serial) return;
        object = this.coverageObject(report);
      } else if (type === 'model') {
        object = (await new GLTFLoader().setWithCredentials(true).loadAsync(url, progress)).scene;
      } else {
        const geometry = await new PLYLoader().setWithCredentials(true).loadAsync(url, progress);
        geometry.computeBoundingBox();
        const size = geometry.boundingBox.getSize(new THREE.Vector3()).length();
        object = new THREE.Points(geometry, new THREE.PointsMaterial({size: size * .0018, vertexColors: geometry.hasAttribute('color'), color: geometry.hasAttribute('color') ? 0xffffff : 0x8fe4c2, sizeAttenuation: true}));
      }
      if (serial !== this.serial) {
        const textures=new Set();
        object.traverse(o => {o.geometry?.dispose(); [].concat(o.material || []).forEach(m => {Object.values(m).forEach(v=>{if(v?.isTexture)textures.add(v);});m.dispose();});});
        textures.forEach(t=>t.dispose());
        return;
      }
      this.model = object;
      const box = new THREE.Box3().setFromObject(object);
      const center = box.getCenter(new THREE.Vector3());
      this.origin = center.clone();
      this.size = box.getSize(new THREE.Vector3());
      object.position.sub(center);
      this.originalMaps = new WeakMap();
      let triangles = 0, vertices = 0;
      object.traverse(o => {
        if (o.geometry) {
          vertices += o.geometry.attributes.position?.count || 0;
          if (o.isMesh) triangles += (o.geometry.index?.count || o.geometry.attributes.position.count) / 3;
        }
        [].concat(o.material || []).forEach(m => this.originalMaps.set(m, m.map));
      });
      this.scene.add(object);
      this.boxHelper = new THREE.Box3Helper(new THREE.Box3().setFromObject(object), 0x74b9a0);
      this.scene.add(this.boxHelper);
      this.apply(this.settings);
      this.reset();
      if (type === 'coverage' && this.pendingSuggestion) this.focusSuggestion(this.pendingSuggestion);
      this.message.hidden = true;
      this.onInfo({type, vertices, triangles, size: this.size.toArray(), ...object.userData.captureInfo});
    } catch (error) {
      if (serial !== this.serial) return;
      console.error(error);
      this.key = '';
      this.message.textContent = '预览无法载入。请确认浏览器支持 WebGL，或下载模型查看。';
    }
  }
  coverageObject(report) {
    const group = new THREE.Group();
    group.userData.captureInfo={cameras:report.cameras.length,points:report.point_count,sampledPoints:report.points.length};
    const xyz = report.points.flatMap(p=>p.slice(0,3)), colors=report.points.flatMap(p=>p.slice(3,6).map(x=>x/255));
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position',new THREE.Float32BufferAttribute(xyz,3));
    geometry.setAttribute('color',new THREE.Float32BufferAttribute(colors,3));
    const centers=report.cameras.map(p=>new THREE.Vector3(...p.position));
    const box=new THREE.Box3().setFromPoints(centers), scale=Math.max(box.getSize(new THREE.Vector3()).length(),.01);
    group.add(new THREE.Points(geometry,new THREE.PointsMaterial({size:scale*.002,vertexColors:true})));
    const arrow=(position,direction,color,length)=>{
      const a=new THREE.ArrowHelper(new THREE.Vector3(...direction).normalize(),new THREE.Vector3(...position),length,color,length*.25,length*.13);
      group.add(a);return a;
    };
    report.cameras.forEach(p=>arrow(p.position,p.forward,0x57cdb0,scale*.045));
    this.suggestionPositions = new Map();
    (report.coverage.suggestions||[]).forEach(p=>{
      const direction=p.target.map((v,i)=>v-p.position[i]);
      arrow(p.position,direction,0xffc75b,scale*.1);
      this.suggestionPositions.set(p.id,new THREE.Vector3(...p.position));
      const canvas=document.createElement('canvas');canvas.width=canvas.height=64;
      const ctx=canvas.getContext('2d');ctx.fillStyle='#ffc75b';ctx.beginPath();ctx.arc(32,32,29,0,Math.PI*2);ctx.fill();
      ctx.fillStyle='#111b25';ctx.font='bold 32px system-ui';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(p.id,32,33);
      const sprite=new THREE.Sprite(new THREE.SpriteMaterial({map:new THREE.CanvasTexture(canvas),depthTest:false}));
      sprite.position.copy(new THREE.Vector3(...p.position));sprite.scale.setScalar(scale*.035);group.add(sprite);
      sprite.onBeforeRender=(renderer,scene,camera)=>{
        const point=sprite.getWorldPosition(new THREE.Vector3()).applyMatrix4(camera.matrixWorldInverse);
        const worldSize=2*Math.max(.001,-point.z)*Math.tan(camera.fov*Math.PI/360)*24/Math.max(1,renderer.domElement.clientHeight);
        sprite.scale.setScalar(worldSize);sprite.updateMatrixWorld();
      };
    });
    this.coverageTarget = report.coverage.target ? new THREE.Vector3(...report.coverage.target) : box.getCenter(new THREE.Vector3());
    return group;
  }
  focusSuggestion(id) {
    this.pendingSuggestion = id;
    const pos=this.suggestionPositions?.get(id);
    if(!pos||!this.origin||!this.model)return;
    const target=this.coverageTarget.clone().sub(this.origin);
    const camera=pos.clone().sub(this.origin);
    this.camera.position.copy(target.clone().add(camera.sub(target).multiplyScalar(1.6)));
    this.controls.target.copy(target);this.controls.update();
    this.pendingSuggestion = null;
  }
  reset() {
    if (!this.model) return;
    const radius = Math.max(this.size.length() / 2, .01);
    this.camera.position.set(radius * 2, radius * 1.4, radius * 2);
    this.camera.near = radius / 1000;
    this.camera.far = radius * 100;
    this.camera.updateProjectionMatrix();
    this.controls.target.set(0, 0, 0);
    this.controls.update();
  }
  apply(settings) {
    this.settings = settings;
    if (this.boxHelper) this.boxHelper.visible = settings.bounds;
    this.model?.traverse(o => {
      if (!o.isMesh) return;
      for (const material of [].concat(o.material || [])) {
        material.wireframe = settings.wireframe;
        material.map = settings.texture ? this.originalMaps.get(material) : null;
        material.needsUpdate = true;
      }
    });
  }
}
