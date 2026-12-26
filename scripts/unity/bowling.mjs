// An original alley around the measured lane. Unity supplies the poses of
// the camera, ball and ten compound bodies. There is no browser-side solver.
import * as T from 'three';

function boards() {
  const tile = document.createElement('canvas');
  tile.width = 512; tile.height = 2048;
  const c = tile.getContext('2d');
  for (let x = 0; x < tile.width; x += 32) {
    for (let y = -x*11 % 512; y < tile.height; y += 512) {
      c.fillStyle = `hsl(${28 + (x+y)%5} 68% ${61 + Math.abs(x*7+y*3)%12}%)`;
      c.fillRect(x, y, 32, 512);
      c.fillStyle = '#6623203d'; c.fillRect(x,y,1,512); c.fillRect(x,y,32,1);
      c.fillStyle = '#6e382118';
      for (let j = 0; j < 32; j++) c.fillRect(x+j, y+(j*173)%415, 1, 40+(j*83)%170);
    }
  }
  for (let i = -3; i <= 3; i++) {
    const x = 256+64*i, y = 750 + 54*Math.abs(i);
    c.fillStyle = '#703947';
    c.beginPath(); c.moveTo(x, y); c.lineTo(x+9,y+49); c.lineTo(x-9,y+49); c.fill();
    c.beginPath(); c.arc(x,1500,6,0,Math.PI*2); c.fill();
  }
  const map = new T.CanvasTexture(tile);
  map.wrapT = T.RepeatWrapping; map.repeat.y = 5;
  map.anisotropy = 8; map.colorSpace = T.SRGBColorSpace;
  return map;
}

export function bowling(renderer, {size, center, bodies, fov}) {
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(fov, 1, .02, 80);
  scene.background = new T.Color(0x18132e);
  const top = center.y + size.y/2, end = center.x + size.x/2;
  const light = new T.DirectionalLight(0xffe6cb, 2.2);
  light.position.set(-3,6,2);
  const rim = new T.DirectionalLight(0xff98b4, 2);
  rim.position.set(4,2,-3);
  scene.add(light, rim, new T.HemisphereLight(0xe3faff,0x795899,1.6));
  const cube = new T.BoxGeometry();
  function box(color, x,y,z, w,h,d) {
    const obj = new T.Mesh(cube, new T.MeshBasicMaterial({color}));
    obj.position.set(x,y,z); obj.scale.set(w,h,d); scene.add(obj);
    return obj;
  }
  const floor = new T.Mesh(new T.PlaneGeometry(size.z,size.x),
    new T.MeshPhongMaterial({map:boards(), specular:0x80523b, shininess:12}));
  floor.rotation.order = 'YXZ'; floor.rotation.set(-Math.PI/2,-Math.PI/2,0);
  floor.position.set(center.x,top,-center.z); scene.add(floor);
  box(0x342545, center.x, top-.16, 0, size.x,.31,size.z);
  box(0x0c0a20, end+.85, .32, 0, .1,1.5,20);
  box(0x633c77, end+.81, 1.75, 0, .1,1.7,20);
  box(0xffc98c, end+.72, .91, 0, .08,.045,20);
  for (const side of [-1,1]) {
    const edge = side * size.z/2;
    box(0x14132c, center.x,top-.13,edge+side*.13, size.x,.1,.27);
    box(0x65ecff, center.x,top,edge, size.x,.006,.009);
    box(0x483960, center.x,top-.12,edge+side*.3, size.x,.25,.1);
    box(0xff708c, center.x,top+.01,edge+side*.3, size.x,.01,.035);
    box(0x27203e, center.x,top-.2,side*3, size.x,.3,4.4);
    for (let n = 0; n < 9; n++) {
      const color = [0xff6d91,0xffb574,0xffe7c2,0x88e7f3][n%4];
      box(color,end+.7,1.68,side*(.65+n*.47), .06,1.72,.19).rotation.x = side*.48;
      const x = end - n*2.5;
      box(0x3e305e,x,1.2,side*1.85, .21,2.75,.14);
      box(color,x-.11,1.2,side*1.85, .02,2.5,.05);
    }
    for (const y of [.25,.31,1.4,2.36]) box(y<1 ? 0xffad75 : 0x73dae9,center.x,y,side*1.73,size.x,.025,.04);
    box(0x33244f,center.x,1.25,side*1.96,size.x,3,.14);
    box(0xfff3db,center.x,2.54,side*.57,size.x,.035,.13);
  }
  const ivory = new T.MeshPhongMaterial({color:0xfff7e4, shininess:40});
  const profile = [[0,0],[.51,0],[.63,.035],[.96,.21],[1,.29],[.96,.36],[.52,.57],
    [.46,.63],[.46,.67],[.47,.70],[.5,.74],[.65,.83],[.66,.9],[.56,.95],[.35,.987],[0,1]];
  const pin = new T.LatheGeometry(profile.map(([r,h]) => new T.Vector2(r,h)),32).toNonIndexed();
  const glaze = new T.MeshPhongMaterial({vertexColors:true, shininess:40});
  const colors = [], red = new T.Color(0xec264b);
  for (let j = 0; j < pin.attributes.position.count; j++) {
    const ring = Math.floor(j/6) % (profile.length-1);
    colors.push(...(ring === 7 || ring === 9 ? red : ivory.color).toArray());
  }
  pin.setAttribute('color', new T.Float32BufferAttribute(colors,3));
  const ball = new T.SphereGeometry(1,40,32);
  const blue = new T.MeshPhongMaterial({color:0x1853df, specular:0xb2dfff, shininess:38});
  const models = bodies.map(({x,y,z},id) => {
    const obj = new T.Group();
    if (id) {
      const mesh = new T.Mesh(pin,glaze);
      mesh.scale.set(x/2,y,z/2); mesh.rotation.x = -Math.PI/2; obj.add(mesh);
    } else {
      obj.scale.setScalar(x/2);
      obj.add(new T.Mesh(ball,blue));
      for (const offset of [-.18,.18]) {
        const band = new T.Mesh(new T.TorusGeometry(.985,.023,8,48),ivory);
        band.position.z = offset; obj.add(band);
      }
      for (const [a,b] of [[-.16,.18],[.16,.18],[0,-.2]]) {
        const hole = new T.Mesh(ball,new T.MeshBasicMaterial({color:0x0a142c}));
        hole.position.set(a,b,1).normalize();
        hole.quaternion.setFromUnitVectors(new T.Vector3(0,0,1),hole.position);
        hole.scale.set(.104,.104,.008); obj.add(hole);
      }
    }
    const shadow = new T.Mesh(new T.CircleGeometry(x*.67,24),
      new T.MeshBasicMaterial({color:0x311732,transparent:true,opacity:.38}));
    shadow.rotation.x = -Math.PI/2;
    scene.add(shadow,obj);
    return {obj,shadow};
  });
  function pose(model, {position:p, rotation:q}) {
    model.position.set(p.x,p.y,-p.z);
    model.quaternion.set(-q.x,-q.y,q.z,q.w);
  }
  return ({entities}, aspect) => {
    pose(camera,entities.camera);
    camera.aspect = aspect;
    camera.zoom = Math.min(1,aspect/.92);
    camera.updateProjectionMatrix();
    models.forEach(({obj,shadow},id) => {
      pose(obj,entities[id]);
      const {x,y,z} = obj.position;
      shadow.position.set(x,top+.001,z);
      shadow.visible = y > top-.02 && x < end && Math.abs(z) < size.z/2;
    });
    renderer.render(scene,camera);
  };
}
