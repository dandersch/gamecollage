// An original offshore range. The pose, thrust and verdict come from
// Unity, including when the playhead moves backwards across touchdown.
import * as T from 'three';

export function landing(renderer, {target}) {
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(40, 1, .2, 600);
  const sun = new T.DirectionalLight(0xffdeb1, 2.6);
  sun.position.set(6, 5, -2);
  scene.add(sun, new T.HemisphereLight(0xfff2ff, 0xa48eda, 1.85));
  scene.fog = new T.Fog(0xab6291, 145, 370);
  const ship = new T.Group(), pad = new T.Group(), jet = new T.Group();
  pad.position.set(target.x, target.y, -target.z);
  scene.add(ship, pad);
  const navy = 0x252345, red = 0xf14832, white = 0xfff2d9;
  const materials = new Map(), cube = new T.BoxGeometry();
  function mesh(parent, shape, color, x, y, z) {
    if (!materials.has(color)) materials.set(color, new T.MeshPhongMaterial({color, shininess:12}));
    const obj = new T.Mesh(shape, materials.get(color));
    obj.position.set(x,y,z); parent.add(obj);
    return obj;
  }
  function box(parent, color, x,y,z, w,h,d) {
    const obj = mesh(parent,cube,color,x,y,z);
    obj.scale.set(w,h,d);
    return obj;
  }
  function cylinder(parent, color, y,h,r, top=r) {
    return mesh(parent,new T.CylinderGeometry(top,r,h,32),color,0,y,0);
  }
  // The four landing struts span the engine bell. The body origin is
  // above the feet, not at the geometric centre of the rocket.
  cylinder(ship,navy,.25,1.4,1.65,1.2);
  cylinder(ship,white,12.5,23,2.1);
  cylinder(ship,red,24.8,1.6,2.1);
  cylinder(ship,white,26.5,1.8,2.1,1.7);
  cylinder(ship,red,29.1,3.4,1.7,.08);
  for (const y of [1.2,3.8,19.5,23.9]) cylinder(ship,navy,y,.38,2.14);
  for (const y of [4.5,18.9]) cylinder(ship,red,y,.6,2.13);
  for (let j = 0; j < 4; ++j) {
    const side = new T.Group(); ship.add(side); side.rotation.y = j*Math.PI/2;
    box(side,navy,0,10,-2.08,.23,10,.18);
    box(side,red,0,2,2.65,.48,6.8,1.6).rotation.x = -.24;
    box(side,navy,0,1.65,4.12,.38,8.72,.44).rotation.x = -.56;
    box(side,white,0,-.16,4.2,.26,5.55,.32).rotation.x = -.84;
    box(side,navy,0,-2,6.38,1.65,.4,1.54);
    mesh(side,new T.SphereGeometry(.94,20,14),navy,0,21.7,1.84);
    mesh(side,new T.SphereGeometry(.69,20,14),0x49dcf1,0,21.7,2.14);
  }
  ship.add(jet); jet.position.y = -.45;
  for (const [len,r,color,opacity] of [[17,1.6,0xff6831,.66],[12,1.3,0xffc347,.95],[7,1,0xfffee3,1]]) {
    const flame = new T.Mesh(new T.CylinderGeometry(r,.02,len,12),
      new T.MeshBasicMaterial({color,transparent:true,opacity,depthWrite:false}));
    jet.add(flame); flame.position.y = -len/2;
  }
  const sea = mesh(scene,new T.PlaneGeometry(840,450),0x3b467c,0,-5,-110);
  sea.rotation.x = -Math.PI/2;
  const ripple = new T.InstancedMesh(cube,new T.MeshBasicMaterial(),700);
  const tile = new T.Object3D();
  for (let i=0;i<700;i++) {
    const x = (i*173.37)%390-195, z = (i*i*3.173)%340-290;
    tile.position.set(x,-4.94,z); tile.scale.set(1+i%10,.05,.25+(i%5)*.1); tile.updateMatrix();
    ripple.setMatrixAt(i,tile.matrix);
    ripple.setColorAt(i,new T.Color(Math.abs(x+z*.27)<18 ? 0xffad84 : i%2 ? 0x7372aa : 0x54528b));
  }
  scene.add(ripple);
  cylinder(pad,navy,-2.8,5.4,22,26);
  cylinder(pad,0x555577,-.25,.5,26);
  for (const [r,w,color] of [[25,.5,red],[21,.22,white],[13,.85,white],[7,.4,0xffbc65]]) {
    mesh(pad,new T.RingGeometry(r-w,r,64),color,0,.04,0).rotation.x = -Math.PI/2;
  }
  for (let i=0;i<24;i++) {
    const a = i*Math.PI/12, x = Math.sin(a), z = Math.cos(a);
    box(pad,i%3 ? white : red,x*17,.04,z*17,.5,.08,i%3 ? 1.4 : 4).rotation.y = a;
    box(pad,navy,x*25,.3,z*25,1.15,.6,1.15);
    box(pad,0x55ffdb,x*25,.83,z*25,.8,.55,.8);
  }
  for (const x of [-33,33]) {
    box(pad,navy,x,-3,-16,11,6,11);
    for (let i=0;i<9;i++) box(pad,i%2 ? red : white,x,i*3,-16,1,3,1);
    box(pad,navy,x,26,-16,4,1,3);
    box(pad,0xffc252,x,27,-16,1.2,1.2,1.2);
  }
  const shadow = mesh(pad,new T.CircleGeometry(1,32),navy,0,.11,0);
  shadow.rotation.x = -Math.PI/2;
  const burst = new T.Group(); pad.add(burst);
  for (let i=0;i<32;i++) {
    const r = 2+(i%6), a=i*2.4;
    mesh(burst,new T.IcosahedronGeometry(r),[0xff6521,0xffbd47,0x4a3653][i%3],
      Math.cos(a)*r*1.6,3+(i*7)%15,Math.sin(a)*r*1.6);
  }
  return ({flight:f,tick}, aspect) => {
    ship.position.set(f[2],f[3],-f[4]);
    ship.quaternion.set(-f[8],-f[9],f[10],f[11]);
    burst.visible = f[19] === 1;
    shadow.visible = ship.visible = !burst.visible;
    shadow.position.set(f[2]-target.x,.11,target.z-f[4]); shadow.scale.setScalar(3.8+f[12]*.035);
    jet.visible = f[14] > 0;
    jet.scale.y = Math.min((f[12]+1.8)/17, (.24+f[14]/850000)*(.94+.06*Math.sin(tick*2)));
    const height = Math.max(0, f[3]-target.y-2.2);
    const range = (100+height*2.16)*Math.max(1,.52/aspect);
    camera.aspect = aspect; camera.updateProjectionMatrix();
    camera.position.set(0,30+height*.92,range);
    camera.lookAt(0,10+height*.48,0);
    renderer.render(scene,camera);
  };
}
