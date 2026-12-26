// Original road markings and bodywork. All solid objects use the dimensions
// and poses of the captured colliders, including the generated slalom.
import * as T from 'three';

function asphalt() {
  const tile = document.createElement('canvas');
  tile.width = tile.height = 1024;
  const c = tile.getContext('2d');
  const g = c.createLinearGradient(0, 0, 1024, 0);
  for (const [x, color] of [[0,'#685197'],[.13,'#343462'],[.5,'#282b56'],[.87,'#343462'],[1,'#685197']])
    g.addColorStop(x, color);
  c.fillStyle = g; c.fillRect(0, 0, 1024, 1024);
  for (let i = 0; i < 1024; i += 128) {
    c.fillStyle = '#b5b3ff32'; c.fillRect(i, 0, 2, 1024); c.fillRect(0, i, 1024, 2);
  }
  for (const x of [0, 1024]) {
    c.save(); c.translate(x,0); if (x) c.scale(-1,1);
    c.fillStyle = '#ffae88'; c.fillRect(0,0,10,1024);
    c.fillStyle = '#fae5db'; c.fillRect(27,0,3,1024);
    for (let y = 0; y < 1024; y += 64) c.fillRect(10,y,13,36);
    c.fillStyle = '#aaa9e5'; c.fillRect(254,0,4,110); c.fillRect(254,512,4,110);
    c.restore();
  }
  for (let y = 0; y < 3; y++) {
    c.beginPath(); c.moveTo(465,450+y*38); c.lineTo(512,429+y*38); c.lineTo(559,450+y*38);
    c.lineWidth = 10; c.strokeStyle = '#8793dc'; c.stroke();
  }
  const map = new T.CanvasTexture(tile);
  map.wrapT = T.RepeatWrapping; map.anisotropy = 8; map.colorSpace = T.SRGBColorSpace;
  return map;
}

export function runner(renderer, initial) {
  const scene = new T.Scene();
  scene.fog = new T.Fog(0xf09ba2, 26, 148);
  const objects = Object.values(initial.entities);
  const follow = objects.find(e => e.fov);
  const player = follow.scripts.FollowPlayer.player;
  const camera = new T.PerspectiveCamera(follow.fov, 1, .1, 160);
  const light = new T.DirectionalLight(0xffecdc, 2.5);
  light.position.set(6,10,-3);
  scene.add(light, new T.HemisphereLight(0xffecff, 0x9381ff, 1.9));
  const unit = new T.BoxGeometry();
  function box(parent, color, x, y, z, w, h, d) {
    const m = new T.Mesh(unit, new T.MeshBasicMaterial({color}));
    m.position.set(x,y,z); m.scale.set(w,h,d); parent.add(m);
    return m;
  }
  const ground = objects.find(e => e.name === 'Ground');
  const end = objects.find(e => e.scripts.EndGameTrigger);
  const width = ground.scale.x * ground.size.x, floor = ground.position.y + ground.scale.y * ground.size.y/2;
  const finish = end.position.z - end.scale.z * end.size.z/2;
  const length = finish + 48;
  const map = asphalt(); map.repeat.y = length / width;
  const road = new T.Mesh(new T.PlaneGeometry(width, length), new T.MeshBasicMaterial({map}));
  road.rotation.x = -Math.PI/2; road.position.set(0, floor, 16-length/2); scene.add(road);
  for (const side of [-1,1]) {
    const x = side * width/2;
    box(scene, 0x312255, x, floor-.55, -length/2, .01, 1.1, length);
    box(scene, 0xffbd8d, x, 2, -finish, .32, 5, .32);
    for (let z = 16; z < finish; z += 16) {
      const pole = box(scene, 0x443565, x+side*.65, -2, -z, .24, 7, .25);
      box(pole, 0xffda9e, 0,.46,0, 1.06,.09,1.06);
    }
  }
  for (let i = 0; i < 32; i++) {
    for (const y of [0,1]) box(scene, (i+y)%2 ? 0x291e48 : 0xfff3ca,
      (i-15.5)*width/32, 4+y*.5, -finish, width/32, .5, .3);
  }
  const body = new T.Mesh(unit, new T.MeshPhongMaterial({color:0x0bf4ed, shininess:50}));
  scene.add(body);
  box(body, 0x134869, 0,0,.501, .91,.51,.01);
  box(body, 0xe8ffff, 0,.03,.512, .71,.12,.01);
  box(body, 0xe8ffff, 0,.502,0, .22,.01,.98);
  const shadow = box(scene, 0x151535, 0, floor+.005,0, 1.18,.01,1.13);
  const burst = new T.Group(); scene.add(burst);
  for (let i = 0; i < 28; i++) {
    const a = i*2.4, r = .45 + i*.05;
    const piece = box(burst, [0x70ffff,0xffbc68,0xfff2b8][i%3],
      Math.cos(a)*r, Math.abs(Math.sin(a*5))*r, Math.sin(a)*r, .17,.17,.17);
    piece.rotation.set(a,a*2,a*3);
  }
  const obstacles = objects.filter(e => e.tag === 'Obstacle');
  const walls = new T.InstancedMesh(unit, new T.MeshPhongMaterial({color:0xff3543}), obstacles.length);
  const stripe = new T.InstancedMesh(unit, new T.MeshBasicMaterial({color:0xffdc9c}), obstacles.length);
  scene.add(walls, stripe);
  const pose = new T.Object3D();
  function place(m, e) {
    const p = e.position, q = e.rotation;
    m.position.set(p.x, p.y, -p.z); m.quaternion.set(-q.x,-q.y,q.z,q.w);
    m.scale.copy(e.size).multiply(e.scale);
  }
  return ({entities}, aspect) => {
    // Unity destroys the player on a loss, leaving the follow camera behind.
    const you = entities[player];
    body.visible = !!you;
    if (you) place(body, you);
    const effect = !you && Object.values(entities).find(e => !e.prefab && e.name === 'BigExplosionEffect');
    burst.visible = !!effect;
    if (effect) burst.position.copy(effect.position).setZ(-effect.position.z);
    shadow.visible = !!you && you.position.y > floor;
    shadow.position.set(body.position.x+.08, floor+.005, body.position.z+.05);
    for (const [i, {id}] of obstacles.entries()) {
      place(pose, entities[id]); pose.updateMatrix(); walls.setMatrixAt(i, pose.matrix);
      pose.translateY(.26); pose.scale.y = .14; pose.scale.z += .01;
      pose.updateMatrix(); stripe.setMatrixAt(i, pose.matrix);
    }
    walls.instanceMatrix.needsUpdate = stripe.instanceMatrix.needsUpdate = true;
    const p = entities[follow.id].position;
    const distance = Math.max(12, 12/aspect);
    camera.aspect = aspect; camera.updateProjectionMatrix();
    camera.position.set(p.x, Math.max(1,p.y)+distance*.43, distance-p.z+follow.scripts.FollowPlayer.offset.z);
    camera.rotation.x = -.225 - Math.max(0, 1-aspect)*.16;
    renderer.render(scene, camera);
  };
}
