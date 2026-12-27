// A physics view for unfamiliar scenes. The checkpoint supplies geometry;
// only the guest moves bodies and determines when they disappear.
import * as T from 'three';

export function colliders(renderer, {bodies, layout, player}) {
  const scene = new T.Scene(), camera = new T.OrthographicCamera();
  const actors = bodies.map(() => new T.Group());
  const start = new T.Vector3().copy(bodies[player]);
  const root = new T.Group();
  root.scale.z = -1; // Unity looks along positive Z.
  root.add(...actors);
  scene.add(root, new T.HemisphereLight(0xe5f6ff, 0x7350ae, 1.85));
  const sun = new T.DirectionalLight(0xfff1dc, 2.3);
  sun.position.set(-4, 8, 4);
  scene.add(sun);
  const cube = new T.BoxGeometry(), edges = new T.EdgesGeometry(cube);
  const ball = new T.SphereGeometry(.5, 32, 20);
  const paint = color => new T.MeshPhongMaterial({color, shininess:35});
  const mint = paint(0x35f4cc), coral = paint(0xff5979), gold = paint(0xffca58);
  const deck = paint(0x494589), wall = paint(0x7566ba);
  const gate = new T.MeshBasicMaterial({color:0xffc95c, transparent:true, opacity:.16, depthWrite:false});
  const threshold = new T.LineBasicMaterial({color:0xffda71});
  const outline = new T.LineBasicMaterial({color:0xb4a3fa, transparent:true, opacity:.62});
  const stripe = new T.MeshBasicMaterial({color:0x183350});
  const bounds = new T.Box3();
  for (const shape of layout.filter(s => s.body === player)) {
    const box = new T.Box3().setFromCenterAndSize(shape.center, shape.size);
    bounds.union(box);
  }
  const offset = bounds.getCenter(new T.Vector3());
  const size = bounds.getSize(new T.Vector3());
  const unit = Math.max(size.x, size.y, size.z) || 1;
  const vertical = size.y > 2 * Math.max(size.x, size.z);
  const span = unit * (vertical ? 3.6 : 12);
  for (const {body, center, size, rotation, sphere, trigger} of layout) {
    const movable = body >= 0;
    const extent = Math.max(size.x, size.y, size.z);
    if (!extent || (trigger && extent > span)) continue;
    // Large mesh bounds often enclose the whole level. A solid box here
    // would bury the playable surface, so show only the reference grid.
    if (!movable && Math.min(size.x, size.z) > span && center.y + size.y/2 > start.y) continue;
    const material = body === player ? mint : trigger ? (movable ? gold : gate) : movable ? coral :
      center.y + size.y/2 < start.y ? deck : wall;
    const mesh = new T.Mesh(sphere ? ball : cube, material);
    mesh.position.copy(center);
    mesh.quaternion.set(rotation.x, rotation.y, rotation.z, rotation.w);
    mesh.scale.copy(size);
    if (!sphere) mesh.add(new T.LineSegments(edges, material === gate ? threshold : outline));
    if (sphere && body === player) {
      const band = new T.Mesh(new T.TorusGeometry(.49, .023, 8, 48), stripe);
      band.rotation.x = Math.PI/3;
      mesh.add(band);
    }
    (movable ? actors[body] : root).add(mesh);
  }

  // A world-anchored grid makes motion legible even with a single body
  // in empty space. Its phase is a function of pose, never elapsed time.
  const grid = new T.GridHelper(6*span, 72, 0x716da8, 0x575184);
  grid.material.transparent = true;
  grid.material.opacity = .55;
  if (vertical) grid.rotation.x = Math.PI/2;
  scene.add(grid);
  const ring = new T.Mesh(new T.RingGeometry(.65*unit, (vertical ? .66 : .69)*unit, 48),
    new T.MeshBasicMaterial({color:0x84ffda, side:T.DoubleSide, depthTest:false, transparent:true}));
  if (!vertical) ring.rotation.x = -Math.PI/2;
  scene.add(ring);
  const target = new T.Vector3();
  return ({entities}, aspect) => {
    actors.forEach((obj, i) => {
      const {active, position, rotation} = entities[i];
      obj.visible = active;
      if (!active) return;
      obj.position.copy(position);
      obj.quaternion.set(rotation.x, rotation.y, rotation.z, rotation.w);
    });
    const live = actors[player];
    target.copy(offset).applyQuaternion(live.quaternion).add(live.position);
    target.z *= -1;
    ring.visible = live.visible;
    ring.position.copy(target);
    if (!vertical) ring.position.y -= size.y*.45;
    const snap = x => Math.round(x/(span/12)) * (span/12);
    if (vertical) grid.position.set(snap(target.x), snap(target.y), target.z-unit);
    else grid.position.set(snap(target.x), start.y - size.y*.49, snap(target.z));
    // Leave room to see movement relative to the start, without losing
    // fast bodies off the edge of a narrow screen.
    const drift = .16*span*Math.min(aspect, 1);
    target.x -= drift * Math.tanh((live.position.x - start.x)/drift);
    if (vertical) target.y -= drift * Math.tanh((live.position.y - start.y)/drift);
    else target.z += drift * Math.tanh((live.position.z - start.z)/drift);
    // Keep the same playable radius on the shorter screen axis.
    const half = span * .5 / Math.min(1, aspect);
    camera.left = -half*aspect; camera.right = half*aspect;
    camera.bottom = -half; camera.top = half;
    camera.far = span*10;
    camera.position.set(0, vertical ? 0 : span*2, span).add(target);
    camera.lookAt(target);
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
  };
}
