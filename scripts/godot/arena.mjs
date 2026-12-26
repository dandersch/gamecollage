// Original rooftop and robots. Godot owns motion, the animation pivots,
// hit detection and lifetimes. The renderer never advances a body.
import * as T from 'three';
import {RoundedBoxGeometry} from 'three/addons/geometries/RoundedBoxGeometry.js';

function paint(w, h, draw) {
  const canvas = document.createElement('canvas');
  canvas.width = w; canvas.height = h;
  draw(canvas.getContext('2d'));
  const map = new T.CanvasTexture(canvas);
  map.colorSpace = T.SRGBColorSpace;
  map.anisotropy = 4;
  return map;
}

function roof(c) {
  const g = c.createRadialGradient(500,390,40,500,480,760);
  g.addColorStop(0,'#4389a4'); g.addColorStop(1,'#1a385e');
  c.fillStyle = g; c.fillRect(0,0,1024,1024);
  for (let x = 0; x < 1024; x+=128) for (let y = 0; y < 1024; y+=128) {
    c.fillStyle = '#10284759'; c.fillRect(x,y,128,2); c.fillRect(x,y,2,128);
    c.fillStyle = '#79e3ec40'; c.fillRect(x+2,y+2,124,1);
    c.fillRect(x+7,y+7,4,4); c.fillRect(x+118,y+118,4,4);
  }
  c.translate(512,512);
  c.strokeStyle = '#a9f7ff61'; c.lineWidth = 3;
  c.strokeRect(-457,-457,914,914);
  for (const r of [122,134,348]) {
    c.setLineDash(r === 134 ? [10,6] : []);
    c.beginPath(); c.ellipse(0,0,r,r*.88,0,0,2*Math.PI); c.stroke();
  }
  for (let side = 0; side < 4; side++) {
    c.fillStyle = '#142645'; c.fillRect(-512,-512,1024,37);
    c.fillStyle = '#7de8f3'; c.fillRect(-432,-498,864,4);
    c.fillStyle = '#132b4e'; c.fillRect(-167,-506,334,24);
    for (let i = -3; i <= 3; ++i) {
      c.fillStyle = '#ffbf61';
      c.beginPath(); c.moveTo(i*41-15,-502); c.lineTo(i*41+9,-502);
      c.lineTo(i*41+19,-485); c.lineTo(i*41-5,-485); c.closePath(); c.fill();
    }
    c.fillStyle = '#9df9ff8c';
    for (const y of [-416,-391]) {
      c.beginPath(); c.moveTo(-43,y-12); c.lineTo(0,y+2); c.lineTo(43,y-12);
      c.lineTo(43,y-3); c.lineTo(0,y+11); c.lineTo(-43,y-3); c.fill();
    }
    c.fillRect(-455,-455,81,10); c.fillRect(-455,-455,10,81);
    c.rotate(Math.PI/2);
  }
}

function towers(c) {
  const g = c.createLinearGradient(0,0,0,1024);
  g.addColorStop(0,'#8552a2'); g.addColorStop(.48,'#352e6e'); g.addColorStop(1,'#17132f');
  c.fillStyle = g; c.fillRect(0,0,2048,1024);
  let seed = 97;
  const rand = n => ((seed = Math.imul(seed,16807) >>> 0) >>> 8) % n;
  for (let row = -1; row < 10; row++) for (let x = -80; x < 2048; x+=95+rand(94)) {
    const y = row*112 + rand(128), w = 64+rand(95), d = 36+rand(53);
    c.fillStyle = '#201841'; c.fillRect(x,y,w,300);
    c.fillStyle = '#2d2454'; c.fillRect(x+4,y+3,w-8,d-7);
    c.fillStyle = '#524078'; c.fillRect(x,y,w,5); c.fillRect(x,y,5,d);
    c.fillStyle = ['#72bde4','#ff838f','#ab8cf7'][rand(3)];
    c.fillRect(x+10,y+d-2,w-20,3);
    for (let a = x+9; a < x+w-10; a+=12) for (let b = y+d+12; b < y+215; b+=15) {
      if (!rand(3)) continue;
      c.fillStyle = ['#4c508c','#635799','#aa77af','#ffb3a4'][rand(4)]; c.fillRect(a,b,5,6);
    }
    c.fillStyle = '#20183f'; c.fillRect(x+10,y+9,w*.42,d*.35);
    c.fillStyle = '#423065'; c.fillRect(x+10,y+6,w*.42,d*.35);
  }
  const haze = c.createRadialGradient(1024,330,250,1024,510,1100);
  haze.addColorStop(0,'#6f55b084'); haze.addColorStop(1,'#120f32d9');
  c.fillStyle = haze; c.fillRect(0,0,2048,1024);
}

export function arena(renderer, stage) {
  const scene = new T.Scene(), eye = new T.OrthographicCamera(-1,1,1,-1,.1,120);
  const x = stage.walls.map(p => p[0]), z = stage.walls.map(p => p[1]);
  const w = Math.max(...x)-Math.min(...x), d = Math.max(...z)-Math.min(...z);
  const cx = Math.min(...x)+w/2, cz = Math.min(...z)+d/2;
  eye.rotation.set(...stage.camera.slice(3),'YXZ');
  eye.position.fromArray(stage.camera).addScaledVector(eye.getWorldDirection(new T.Vector3()), -20);
  const city = paint(2048,1024,towers);
  city.wrapS = city.wrapT = T.RepeatWrapping;
  scene.background = city;
  scene.add(new T.HemisphereLight(0xe5faff,0xa283cd,1.8));
  const sun = new T.DirectionalLight(0xffedbc,2.3);
  sun.position.set(-5,9,4); scene.add(sun);
  const cube = new T.BoxGeometry(), round = new RoundedBoxGeometry(1,1,1,2,.23);
  const ball = new T.SphereGeometry(.5,20,14), disk = new T.CircleGeometry(1,32);
  const materials = new Map();
  function part(group, shape, color, x,y,z, a,b,c) {
    if (!materials.has(color)) materials.set(color, new T.MeshPhongMaterial({color, shininess:25}));
    const mesh = new T.Mesh(shape, materials.get(color));
    group.add(mesh); mesh.position.set(x,y,z); mesh.scale.set(a,b,c);
    return mesh;
  }
  const deck = new T.Mesh(new T.PlaneGeometry(w,d), new T.MeshBasicMaterial({map:paint(1024,1024,roof)}));
  deck.rotation.x = -Math.PI/2; deck.position.set(cx,0,cz); scene.add(deck);
  part(scene,cube,0x1c1b3c,cx,-3.51,cz,w,7,d);
  for (let j = 0; j < 7; j++) {
    part(scene,cube,0x302851,cx,-.4-j,cz+d/2,w,.22,.3);
    for (let i = -5; i <= 5; i++)
      part(scene,cube,(i+j)%3 ? 0x445189 : 0x70dfeb,cx+i*2.3,-.72-j,cz+d/2,1.75,.15,.08);
  }
  for (const i of [-1,1]) for (const j of [-1,1]) {
    const a = cx+i*(w/2-.35), b = cz+j*(d/2-.35);
    part(scene,round,0x1a2444,a,.48,b,1.22,1.44,1.22);
    part(scene,round,0xffad38,a,1.11,b,1.09,.34,1.09);
    part(scene,round,0x643746,a,1.34,b,.76,.22,.76);
  }
  const shadow = new T.MeshBasicMaterial({color:0x0b1231,transparent:true,opacity:.44,depthWrite:false});
  const ring = new T.Mesh(new T.RingGeometry(1.15,1.24,48),new T.MeshBasicMaterial({color:0x8ffff2}));
  ring.rotation.x = -Math.PI/2; scene.add(ring);
  function robot(player) {
    const group = new T.Group(), shade = new T.Mesh(disk,shadow);
    scene.add(group,shade); shade.rotation.x = -Math.PI/2;
    const armor = player ? 0x23edcd : 0xfa3f49, ink = 0x191832;
    part(group,round,ink,0,.04,0,1.45,.79,1.56);
    part(group,round,armor,0,.39,0,1.62,.89,1.61);
    part(group,round,ink,0,.45,.62,1.49,.62,.49);
    for (const sign of [-1,1]) {
      part(group,round,player ? 0x8fffff : 0xffcb5b,sign*.32,.47,.87,.18,.29,.08).rotation.z = player ? 0 : sign*-.5;
      part(group,round,ink,sign*.77,-.13,0,.48,.54,1.76);
      part(group,round,player ? 0xf2f5ea : 0xd02543,sign*.8,.09,0,.47,.39,1.6);
      if (!player) part(group,round,0xffb453,sign*.46,.78,-.12,.17,.16,1.1);
    }
    if (player) {
      part(group,round,ink,0,.39,-.72,1.33,.54,.32);
      for (const x of [-.32,0,.32]) part(group,round,0x83ffee,x,.4,-.89,.19,.17,.08);
      part(group,round,0xe7faf5,0,.78,-.05,1.43,.31,1.28);
      part(group,cube,ink,0,1.11,0,.09,.51,.09);
      part(group,ball,0xffcc4d,0,1.45,0,.48,.48,.48);
    }
    return {group, shade};
  }
  const hero = robot(true), bots = [];
  return (state, aspect) => {
    const height = Math.max(stage.size*1.35, (w+3)/aspect);
    eye.top = height*.49; eye.bottom = eye.top-height;
    eye.right = aspect*height/2; eye.left = -eye.right;
    eye.updateProjectionMatrix();
    city.repeat.set(aspect*height/76,height/38);
    city.offset.set((1-city.repeat.x)/2,(1-city.repeat.y)/2);
    let used = 0;
    hero.group.visible = hero.shade.visible = ring.visible = false;
    for (const body of Object.values(state.entities)) {
      const {group, shade} = body.controlled ? hero : (bots[used++] ??= robot(false));
      const {x, y, z} = body.position;
      group.visible = true;
      group.position.fromArray(body.pivot);
      group.rotation.set(...body.rotation,'YXZ');
      group.rotateY(Math.PI); // Godot looks along local -Z.
      shade.visible = Math.abs(x-cx) < w/2 && Math.abs(z-cz) < d/2;
      shade.position.set(x+.1,.01,z-.12); shade.scale.set(1.08,1.18,1);
      if (body.controlled) {
        ring.visible = true; ring.position.set(x,.03,z);
        ring.scale.setScalar(1+.07*y);
      }
    }
    for (; used < bots.length; used++) bots[used].group.visible = bots[used].shade.visible = false;
    renderer.render(scene,eye);
  };
}
