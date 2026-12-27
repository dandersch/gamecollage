import * as T from 'three';

const color = c => new T.Color().copy(c).convertSRGBToLinear();
const floats = data => new Float32Array(Uint8Array.fromBase64(data).buffer);

function geometry({positions, normals, uv, indices, counts, primitive, size, center}) {
  if (primitive) {
    const shape = primitive === 'sphere' ? new T.SphereGeometry(.5, 32, 20) :
      primitive === 'drum' ? new T.CylinderGeometry(.5, .5, 1, 48) : new T.BoxGeometry();
    shape.scale(Math.max(.001,size.x), Math.max(.001,size.y), Math.max(.001,size.z));
    shape.translate(center.x, center.y, center.z);
    shape.clearGroups();
    shape.addGroup(0, shape.index.count, 0);
    return shape;
  }
  const g = new T.BufferGeometry();
  g.setAttribute('position', new T.BufferAttribute(floats(positions), 3));
  if (uv) g.setAttribute('uv', new T.BufferAttribute(floats(uv), 2));
  g.setIndex(new T.BufferAttribute(new Uint32Array(Uint8Array.fromBase64(indices).buffer), 1));
  if (normals) g.setAttribute('normal', new T.BufferAttribute(floats(normals), 3));
  else g.computeVertexNormals();
  let start = 0;
  counts.forEach((count, i) => {
    g.addGroup(start, count, i);
    start += count;
  });
  return g;
}

// A repeated high-poly mesh can dominate both the color and shadow passes.
// Collapse nearby vertices for distant, untextured copies only. Reuse the
// actual positions and normals and retain each submesh's material range.
function distant(g) {
  g.computeBoundingSphere();
  const scale = 16/g.boundingSphere.radius, cells = new Map(), remap = [];
  const p = new T.Vector3();
  for (let i = 0; i < g.attributes.position.count; i++) {
    p.fromBufferAttribute(g.attributes.position, i).sub(g.boundingSphere.center).multiplyScalar(scale).round();
    const key = p.x + 64*p.y + 4096*p.z;
    if (!cells.has(key)) cells.set(key, i);
    remap.push(cells.get(key));
  }
  const low = new T.BufferGeometry(), indices = [];
  low.attributes = g.attributes;
  for (const group of g.groups) {
    const start = indices.length;
    for (let j = group.start; j < group.start+group.count; j+=3) {
      const a = remap[g.index.getX(j)], b = remap[g.index.getX(j+1)], c = remap[g.index.getX(j+2)];
      if (a !== b && b !== c && c !== a) indices.push(a,b,c);
    }
    low.addGroup(start, indices.length-start, group.materialIndex);
  }
  return low.setIndex(indices);
}

// A cut without a live camera can follow a single subject. Project its
// current pose onto the captured path so braking, pausing and rewinding
// also move the camera and any detached markers back along that path.
function followCamera(camera, samples, objects) {
  const moving = new Set();
  for (const s of samples) {
    s.anchor = new T.Vector3().copy(s.anchor);
    s.rotation = new T.Quaternion().copy(s.rotation);
    s.changes = new Map(s.changes.map(({index, matrix}) => {
      moving.add(index);
      return [index, matrix];
    }));
  }
  const initial = objects.map(o => o.matrix.toArray());
  const delta = new T.Vector3(), point = new T.Vector3();
  return position => {
    let best = Infinity, a, b, t;
    for (let i = 1; i < samples.length; i++) {
      const p = samples[i-1].anchor, q = samples[i].anchor;
      delta.subVectors(q, p);
      const u = T.MathUtils.clamp(point.subVectors(position, p).dot(delta) / (delta.lengthSq() || 1), 0, 1);
      const d = point.lerpVectors(p, q, u).distanceToSquared(position);
      if (d < best) { best = d; a = samples[i-1]; b = samples[i]; t = u; }
    }
    camera.position.lerpVectors(a.offset, b.offset, t).add(position);
    camera.quaternion.slerpQuaternions(a.rotation, b.rotation, t);
    for (const i of moving) {
      const left = a.changes.get(i) ?? initial[i], right = b.changes.get(i) ?? initial[i];
      const obj = objects[i];
      obj.visible = (t < .5 ? left : right).length > 0;
      if (!obj.visible) continue;
      if (!left.length || !right.length) obj.matrix.fromArray(left.length ? left : right);
      else for (let j = 0; j < 16; j++) obj.matrix.elements[j] = T.MathUtils.lerp(left[j], right[j], t);
      obj.matrixWorldNeedsUpdate = true;
    }
  };
}

export async function unityView(renderer, {scene:encoded, slots, measured}, player) {
  const stream = new Blob([Uint8Array.fromBase64(encoded)]).stream().pipeThrough(new DecompressionStream('gzip'));
  const g = await new Response(stream).json();
  const scene = new T.Scene();
  const camera = g.ortho ? new T.OrthographicCamera(-1, 1, g.ortho, -g.ortho, g.near, g.far) :
    new T.PerspectiveCamera(g.fov, 1, g.near, g.far);
  const loader = new T.TextureLoader();
  const images = await Promise.all(g.textures.map(data => loader.loadAsync('data:image/png;base64,' + data)));
  for (const image of images) image.colorSpace = T.SRGBColorSpace;
  scene.background = color(g.background);
  if (g.sky.length) {
    const cube = await new T.CubeTextureLoader().loadAsync(g.sky.map(data => 'data:image/jpeg;base64,' + data));
    cube.colorSpace = T.SRGBColorSpace;
    scene.background = scene.environment = cube;
  }
  if (g.density) scene.fog = new T.FogExp2(color(g.fog), g.density);

  // Keep mesh data, transforms and physics in Unity coordinates. Reflect
  // the whole hierarchy once; Three handles winding for negative scales.
  const root = new T.Group();
  root.scale.z = -1;
  scene.add(root);
  const bodies = slots.map(() => new T.Group());
  root.add(...bodies);
  const meshes = g.meshes.map(geometry);
  const materials = g.materials.map(m => {
    const params = {color:measured ? new T.Color().copy(m.color) : color(m.color)};
    if (m.texture >= 0) {
      const map = params.map = images[m.texture].clone();
      map.wrapS = map.wrapT = T.RepeatWrapping;
      map.repeat.copy(m.repeat); map.offset.copy(m.offset);
      map.anisotropy = 4;
    }
    return m.unlit ? new T.MeshBasicMaterial(params) : new T.MeshStandardMaterial({...params,
      metalness:m.metallic, roughness:1-m.smoothness});
  });
  const instances = meshes.map(() => 0), levels = [];
  for (const o of g.instances) instances[o.mesh]++;
  const distantMeshes = meshes.map((mesh, i) => instances[i]*mesh.index.count > 300000 && distant(mesh));
  const objects = g.instances.map(o => {
    const obj = new T.Mesh(meshes[o.mesh], o.materials.map(i => materials[i]));
    // A uniform tint alone makes rotation invisible. Mark the controlled
    // sphere in its own coordinates so the stripe rolls with the body.
    const shape = g.meshes[o.mesh];
    if (measured && slots[o.body] === player && shape.primitive === 'sphere') {
      const band = new T.Mesh(new T.TorusGeometry(.492, .028, 8, 48), new T.MeshBasicMaterial({color:0x74ffdd}));
      band.rotation.x = Math.PI/3;
      band.position.copy(shape.center);
      band.scale.copy(shape.size);
      obj.add(band);
    }
    if (distantMeshes[o.mesh] && obj.material.every(m => !m.map))
      levels.push({obj, near:obj.geometry, far:distantMeshes[o.mesh]});
    obj.matrix.fromArray(o.matrix);
    obj.matrixAutoUpdate = false;
    obj.castShadow = o.cast; obj.receiveShadow = o.receive;
    (bodies[o.body] ?? root).add(obj);
    return obj;
  });
  const follow = g.follow.length > 1 && followCamera(camera, g.follow, objects);
  scene.add(new T.AmbientLight(color(g.ambient), Math.PI));
  if (measured) scene.add(new T.HemisphereLight(0xffffff, 0x867fac, 1.2));
  for (const l of g.lights) {
    if (!l.sun) {
      const light = new T.PointLight(color(l.color), l.intensity, l.range);
      light.position.copy(l.position);
      root.add(light);
      continue;
    }
    // Approximate the exposure difference between URP and Three's
    // energy-normalized diffuse lobe, allowing headroom for sky light.
    const light = new T.DirectionalLight(color(l.color), l.intensity*Math.PI/2);
    const bounds = new T.Box3();
    for (const p of g.bodies) bounds.expandByPoint(p);
    for (const sample of g.follow) bounds.expandByPoint(sample.anchor);
    const span = bounds.getSize(new T.Vector3()).length()*1.6;
    bounds.getCenter(light.target.position);
    light.position.copy(light.target.position).addScaledVector(l.direction, -2*span);
    root.add(light, light.target);
    if (l.shadows && span) {
      light.castShadow = renderer.shadowMap.enabled = true;
      light.shadow.camera = new T.OrthographicCamera(-span, span, span, -span, .01, 4*span);
      light.shadow.mapSize.set(1024, 1024);
      light.shadow.normalBias = span/1500;
      light.shadow.bias = -.0001;
    }
  }

  for (const [i, patch] of g.terrain.entries()) {
    const map = await loader.loadAsync('data:image/jpeg;base64,' + patch.image);
    map.colorSpace = T.SRGBColorSpace;
    const heights = floats(patch.heights), n = Math.sqrt(heights.length)-1;
    const plane = new T.PlaneGeometry(patch.size, patch.size, n, n).rotateX(-Math.PI/2);
    heights.forEach((h, j) => plane.attributes.position.setY(j, h));
    // Leave a hole for the next, more detailed patch.
    const inner = g.terrain[i+1];
    if (inner) {
      const indices = [], radius = n*inner.size/(2*patch.size);
      for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
        if (Math.max(Math.abs(x+.5-n/2), Math.abs(y+.5-n/2)) < radius) continue;
        const start = (y*n+x)*6;
        indices.push(...plane.index.array.subarray(start, start+6));
      }
      plane.setIndex(indices);
    }
    // The terrain pass already contains Unity's lighting. Only the live
    // objects' shadows need to be added on top of it.
    const tile = new T.Mesh(plane, new T.MeshBasicMaterial({map, color:0xdfdfdf}));
    tile.position.set(patch.center.x, 0, -patch.center.z);
    const shadow = new T.Mesh(plane, new T.ShadowMaterial({opacity:.55, depthWrite:false}));
    shadow.receiveShadow = true;
    tile.add(shadow);
    scene.add(tile);
  }
  const sphere = new T.Sphere();
  return ({entities}, aspect) => {
    for (const [i, id] of slots.entries()) {
      const e = entities[id];
      bodies[i].visible = e.active;
      if (!e.active) continue;
      bodies[i].position.copy(e.position);
      bodies[i].quaternion.copy(e.rotation);
    }
    // Detached markers can follow the sampled path even when the guest
    // supplies a more accurate live camera than the sampled one.
    if (follow) follow(bodies[0].position);
    if (entities.camera) {
      camera.position.copy(entities.camera.position);
      camera.quaternion.copy(entities.camera.rotation);
    }
    camera.position.z *= -1;
    camera.quaternion.x *= -1; camera.quaternion.y *= -1;
    if (g.ortho) {
      camera.left = -g.ortho * aspect;
      camera.right = g.ortho * aspect;
    } else camera.aspect = aspect;
    camera.updateProjectionMatrix();
    if (levels.length) root.updateMatrixWorld();
    for (const {obj, near, far} of levels) {
      sphere.copy(near.boundingSphere).applyMatrix4(obj.matrixWorld);
      obj.geometry = camera.position.distanceTo(sphere.center) > 12*sphere.radius ? far : near;
    }
    renderer.render(scene, camera);
  };
}
