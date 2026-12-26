// Original, procedural presentation. Physics and the renderer share the sampled
// support polygon. Unity's +Z points into the screen, Three's points out.
import * as T from 'three';

const tau = 2 * Math.PI;
const flat = color => new T.MeshBasicMaterial({color});
function mesh(parent, geometry, material, y = 0) {
  const m = new T.Mesh(geometry, material);
  m.position.y = y;
  parent.add(m);
  return m;
}

// Paint the boundary markings and the six sectors onto a single deck texture.
function deck(rim) {
  const surface = document.createElement('canvas');
  surface.width = surface.height = 2048;
  const c = surface.getContext('2d');
  c.translate(1024, 1024); c.scale(64, 64);
  const path = (scale, color, width) => {
    c.beginPath();
    for (const p of rim) c.lineTo(p.x * scale, -p.z * scale);
    c.closePath(); c.lineWidth = width; c.strokeStyle = color; c.stroke();
  };
  const glow = c.createRadialGradient(0, -11, 0, 0, -6, 23);
  glow.addColorStop(0, '#9674a8'); glow.addColorStop(.42, '#625792'); glow.addColorStop(1, '#342f60');
  c.fillStyle = glow; c.fillRect(-16, -16, 32, 32);
  c.save(); c.rotate(Math.PI/6);
  for (let i = 0; i < 6; i++) {
    c.rotate(tau/6);
    c.fillStyle = '#251d5038'; c.fillRect(-.016, 2.45, .032, 12);
    c.fillStyle = '#efd9ff4a'; c.fillRect(.016, 2.45, .015, 12);
    c.save(); c.rotate(Math.PI / 6);
    for (let j = -10; j <= 10; j++) {
      c.fillStyle = Math.abs(j) % 5 ? '#ffe3f17d' : '#fff6eb';
      c.fillRect(j * .59 - .026, 11.49, .052, j % 5 ? .12 : .29);
    }
    for (let j = 0; j < 3; j++) {
      c.beginPath(); c.moveTo(-.4, 10.9 - j*.36); c.lineTo(0, 10.67 - j*.36); c.lineTo(.4, 10.9 - j*.36);
      c.strokeStyle = ['#ffcba8','#ffcba88a','#ffcba840'][j]; c.lineWidth = .11; c.stroke();
    }
    c.restore();
  }
  c.restore();
  for (const [radius, width, color] of [[2.42,.05,'#f6e8ff9e'],[2.57,.018,'#ffffff80'],[7.4,.025,'#dfc4ff65']]) {
    c.beginPath(); c.arc(0, 0, radius, 0, tau); c.strokeStyle = color; c.lineWidth = width; c.stroke();
  }
  path(.95, '#35224e', .08); path(.96, '#efabb3', .045);
  path(.985, '#eb7f9e', .32); path(.99, '#ffe1aa', .12);
  const texture = new T.CanvasTexture(surface);
  texture.colorSpace = T.SRGBColorSpace;
  texture.anisotropy = 4;
  return texture;
}

export function view(canvas, initial) {
  const renderer = new T.WebGLRenderer({canvas, alpha: true, antialias: true});
  const scene = new T.Scene();
  const objects = Object.values(initial.entities);
  const {rim} = objects.find(e => e.rim.length);
  const floor = rim[0].y;
  const cameraData = objects.find(e => e.fov);
  const camera = new T.PerspectiveCamera(cameraData.fov, 1, .1, 200);
  const light = new T.DirectionalLight(0xffedde, 2.45);
  light.position.set(-6, 10, 2);
  scene.add(light, new T.HemisphereLight(0xfff5fa, 0x9476dc, 1.7));
  const back = new T.DirectionalLight(0xff9d71, 3);
  back.position.set(3, 3, -8); scene.add(back);

  const outline = new T.Shape(rim.map(p => new T.Vector2(p.x, p.z)));
  const surface = new T.ShapeGeometry(outline);
  const {uv, position} = surface.attributes;
  for (let i = 0; i < uv.count; i++) uv.setXY(i, .5 + position.getX(i)/32, .5 + position.getY(i)/32);
  mesh(scene, surface, new T.MeshBasicMaterial({map: deck(rim)}), floor).rotation.x = -Math.PI/2;
  for (const [top, bottom, y, h, color] of [[1,1,-.18,.35,0x2d2047],[1,1,-.405,.1,0xff9878],
    [1,.93,-.83,.75,0x241a3c],[.93,.92,-1.25,.09,0x935883],[.92,.68,-1.93,1.3,0x19132f]]) {
    const geo = new T.CylinderGeometry(top*rim[0].x, bottom*rim[0].x, h, 6, 1, false, Math.PI/6);
    mesh(scene, geo, flat(color), floor+y);
  }
  const sphere = new T.SphereGeometry(1, 48, 32);
  const player = new T.MeshPhongMaterial({color: 0x19cbee, shininess: 60, specular: 0xffffff});
  const enemy = new T.MeshPhongMaterial({color: 0xff394d, shininess: 60, specular: 0xffadac});
  const band = new T.SphereGeometry(1.006, 48, 8, 0, tau, Math.PI/2-.14, .28);
  const stripe = new T.MeshPhongMaterial({color: 0xf4fbff});
  const dark = new T.MeshPhongMaterial({color: 0x492043});
  const diamond = new T.OctahedronGeometry(.82);
  const gold = new T.MeshStandardMaterial({color: 0xffbf24, flatShading: true, emissive: 0xbc5300});
  const potion = new T.MeshStandardMaterial({color: 0x62ffab, flatShading: true, emissive: 0x147752});
  const shade = new T.CircleGeometry(1, 40);
  const shadow = new T.MeshBasicMaterial({color: 0x211638, transparent: true, opacity: .5, depthWrite: false});
  const halo = mesh(scene, new T.RingGeometry(.97, 1.02, 64), flat(0x83fbff));
  halo.rotation.x = -Math.PI/2;
  const arrow = mesh(scene, new T.ConeGeometry(.28, .45, 4), flat(0xdeffff));
  arrow.rotation.z = Math.PI;
  const warning = mesh(scene, new T.PlaneGeometry(.17, 23), new T.MeshBasicMaterial({color: 0xff6d65, transparent: true, opacity: .75}));
  warning.geometry.rotateX(-Math.PI/2);
  const models = new Map();
  return state => {
    const {entities} = state;
    const yaw = entities[cameraData.parent].yaw;
    const aspect = canvas.clientWidth / canvas.clientHeight;
    const dpr = Math.min(devicePixelRatio, 1.6);
    if (canvas.width !== Math.floor(canvas.clientWidth*dpr) || canvas.height !== Math.floor(canvas.clientHeight*dpr)) {
      renderer.setSize(canvas.clientWidth*dpr, canvas.clientHeight*dpr, false);
      camera.aspect = aspect; camera.updateProjectionMatrix();
    }
    // Pull back enough to see the near edge and to keep the arena on a phone.
    const distance = Math.max(28, 27/aspect);
    const elevation = .60 + Math.max(0, 1 - aspect)*.6;
    const r = distance * Math.cos(elevation);
    camera.position.set(-r*Math.sin(yaw), distance*Math.sin(elevation), r*Math.cos(yaw));
    camera.lookAt(0, -distance*(aspect < 1 ? .085 : .12), 0);
    // Selecting another moment can reuse a spawned id for a different object.
    for (const [id, model] of models) if (!entities[id]?.active || entities[id] !== model.entity) {
      scene.remove(model.ball, model.shade); models.delete(id);
    }
    for (const e of Object.values(entities)) {
      if (e.prefab || !e.active || (!e.radius && !e.trigger)) continue;
      const you = !!e.scripts.PlayerController;
      if (!models.has(e.id)) {
        const ball = e.trigger ? mesh(scene, diamond, e.tag === 'Potion' ? potion : gold) :
          mesh(scene, sphere, you ? player : enemy);
        if (!e.trigger) mesh(ball, band, you ? stripe : dark);
        const spot = mesh(scene, shade, shadow); spot.rotation.x = -Math.PI/2;
        models.set(e.id, {entity: e, ball, shade: spot});
      }
      const {ball, shade: spot} = models.get(e.id);
      const {x, y, z} = e.position, q = e.rotation;
      const radius = e.radius * e.scale.x || .8;
      ball.position.set(x, y, -z);
      ball.scale.setScalar(radius);
      if (e.trigger) ball.rotation.y = -e.yaw;
      else ball.quaternion.set(-q.x, -q.y, q.z, q.w);
      spot.visible = y >= floor && Math.abs(z) < 12.5 && Math.abs(x)*.866 + Math.abs(z)*.5 < 12.5;
      spot.position.set(x + radius*.18, floor+.012, -z + radius*.08);
      spot.scale.set(radius*1.08, radius*.95, 1);
      if (you) {
        const powered = e.scripts.PlayerController.hasPowerUp;
        halo.visible = spot.visible; halo.position.set(x, floor+.035, -z);
        halo.scale.setScalar(radius * (powered ? 1.95 : 1.42));
        halo.material.color.setHex(powered ? 0xffce46 : 0x83fbff);
        arrow.position.set(x, y + radius + .7, -z); arrow.visible = !state.over;
      }
    }
    const stations = objects.find(e => e.scripts.ShootingBall).scripts.ShootingBall;
    const index = stations.rayStation.findIndex(id => entities[id].active);
    warning.visible = index >= 0;
    if (warning.visible) {
      const e = entities[stations.shootingBall[index]];
      warning.rotation.y = -e.yaw;
      warning.position.set(e.position.x + 16*Math.sin(e.yaw), floor+.02, -e.position.z - 16*Math.cos(e.yaw));
    }
    renderer.render(scene, camera);
  };
}
