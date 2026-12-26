// Godot and Three use the same right-handed axes. Godot packs a Transform3D
// as three basis columns and the origin; its front faces wind clockwise.
import * as T from 'three';

function place(object, data, i = 0) {
  object.matrixAutoUpdate = false;
  object.matrix.set(
    data[i], data[i+3], data[i+6], data[i+9],
    data[i+1], data[i+4], data[i+7], data[i+10],
    data[i+2], data[i+5], data[i+8], data[i+11],
    0, 0, 0, 1);
  object.matrixWorldNeedsUpdate = true;
  object.visible = !!(data[i] || data[i+1] || data[i+2]);
}

function geometry(buffers) {
  const mesh = new T.BufferGeometry();
  const [position, normal, uv, indices] = buffers.map((s,i) => {
    const bytes = Uint8Array.from(atob(s), c => c.charCodeAt(0));
    return i === 3 ? new Uint32Array(bytes.buffer) : new Float32Array(bytes.buffer);
  });
  for (let i = 0; i < indices.length; i += 3) [indices[i], indices[i+1]] = [indices[i+1], indices[i]];
  mesh.setAttribute('position', new T.BufferAttribute(position, 3));
  mesh.setAttribute('normal', new T.BufferAttribute(normal, 3));
  mesh.setAttribute('uv', new T.BufferAttribute(uv, 2));
  mesh.setIndex(new T.BufferAttribute(indices, 1));
  return mesh;
}

export async function worldView(renderer, stage) {
  const world = new T.Scene();
  const camera = new T.PerspectiveCamera(stage.fov, 1, .05, 100);
  const loader = new T.TextureLoader();
  async function texture(png) {
    const map = await loader.loadAsync('data:image/png;base64,' + png);
    map.colorSpace = T.SRGBColorSpace;
    return map;
  }
  if (stage.sky) {
    world.background = await texture(stage.sky);
    world.background.mapping = T.EquirectangularReflectionMapping;
    // The separate weapon viewport uses a daylight panorama. The scene
    // camera maps the sky through Godot's filmic exposure instead.
    world.backgroundIntensity = stage.weapons ? .37 : .044;
    world.backgroundRotation.y = -Math.PI / 2;
  } else world.background = new T.Color('#' + stage.background);
  const textures = await Promise.all((stage.textures ?? [stage.atlas]).map(texture));
  for (const atlas of textures) {
    atlas.flipY = false;
    atlas.magFilter = atlas.minFilter = T.NearestFilter;
  }
  const materials = new Map();
  function material({map, color = 'ffffff'}) {
    const key = `${map}:${color}`;
    if (!materials.has(key)) materials.set(key, new T.MeshLambertMaterial({
      color:'#' + color, map:textures[stage.atlas ? 0 : map] ?? null,
    }));
    return materials.get(key);
  }
  const meshes = stage.mesh.map(geometry);
  // Approximate the compatibility renderer's exposure and indirect light.
  // The weapon viewport gets its own fill, independent of the world sun.
  const ambient = new T.AmbientLight('#' + stage.ambient, stage.weapons ? 5 : 3);
  const fill = new T.DirectionalLight(stage.weapons ? 0xf6edff : 0xe1edff, stage.weapons ? 4.5 : 3);
  fill.position.set(0,1,0);
  world.add(fill);
  const light = new T.DirectionalLight(stage.weapons ? 0xfffaff : 0xeaf6ff, stage.weapons ? 6.5 : 9.5);
  const direction = new T.Vector3().fromArray(stage.light).multiplyScalar(32);
  light.position.copy(direction);
  light.castShadow = true;
  Object.assign(light.shadow.camera, {left:-18, right:18, top:18, bottom:-18, near:1, far:64});
  light.shadow.camera.updateProjectionMatrix();
  light.shadow.mapSize.set(1024, 1024);
  light.shadow.normalBias = .025;
  world.add(ambient, light, light.target);
  const moving = [];
  for (const part of stage.world) {
    const node = new T.Mesh(meshes[part.id], material(part));
    if (part.matrix) place(node, part.matrix);
    node.castShadow = node.receiveShadow = true;
    if (part.slot !== undefined) moving.push({node, slot:part.slot});
    world.add(node);
  }
  function draw(pose, aspect, base) {
    for (const {node, slot} of moving) place(node, pose, base + slot*12);
    camera.aspect = aspect;
    camera.zoom = Math.min(1, aspect);
    camera.updateProjectionMatrix();
    const shadows = renderer.shadowMap.enabled;
    renderer.shadowMap.enabled = true;
    renderer.render(world, camera);
    renderer.shadowMap.enabled = shadows;
  }
  if (!stage.weapons) return ({pose}, aspect) => {
    camera.fov = pose[6];
    place(camera, pose, 9);
    light.target.position.fromArray(pose, 3);
    light.position.copy(light.target.position).add(direction);
    draw(pose, aspect, 21);
  };
  // The first-person model lives in a separate viewport with its own FOV.
  const foreground = new T.Scene();
  const item = new T.PerspectiveCamera(stage.itemFov, 1, .01, 12);
  foreground.add(new T.HemisphereLight(0xe4ecff, 0x85879a, 3.4));
  const weapons = stage.weapons.map(({parts}) => {
    const group = new T.Group();
    for (const model of parts) {
      const part = new T.Mesh(meshes[model.id], material(model));
      place(part, model.matrix);
      group.add(part);
    }
    foreground.add(group);
    return group;
  });
  const sprites = await Promise.all(stage.sprites.map(({images, pixel}) => Promise.all(images.map(async png => {
    if (!png) return;
    const map = await texture(png);
    return new T.Mesh(new T.PlaneGeometry(map.image.width*pixel, map.image.height*pixel),
      new T.MeshBasicMaterial({map, side:T.DoubleSide, transparent:true, depthWrite:false}));
  }))));
  const effects = [];
  const crosshair = document.querySelector('#crosshair');
  let weapon;
  return ({pose}, aspect) => {
    camera.position.fromArray(pose, 9);
    camera.rotation.set(pose[12], pose[13], pose[14], 'YXZ');
    // Keep the first target in view on portrait screens. Anchor the item
    // viewport at the bottom right without stretching the weapon.
    const h = Math.min(1, aspect), w = Math.max(1.6*h, aspect);
    item.setViewOffset(w, h, w-aspect, h-1, aspect, 1);
    if (weapon !== pose[4]) {
      weapon = pose[4];
      weapons.forEach((node, i) => node.visible = i === weapon);
      crosshair.src = 'data:image/png;base64,' + stage.weapons[weapon].crosshair;
    }
    const hand = 15 + stage.enemies*3;
    place(weapons[weapon], pose, hand);
    for (const node of effects) node.visible = false;
    for (let i = hand + (moving.length+1)*12, j = 0; i < pose.length; i += 15, j++) {
      const type = pose[i], sprite = sprites[type][pose[i+1]];
      const node = effects[j] ??= new T.Mesh(sprite.geometry, sprite.material);
      node.geometry = sprite.geometry;
      node.material = sprite.material;
      const scene = type === 0 ? foreground : world;
      if (node.parent !== scene) scene.add(node);
      place(node, pose, i+3);
    }
    draw(pose, aspect, hand+12);
    renderer.autoClear = false;
    renderer.clearDepth();
    renderer.render(foreground, item);
    renderer.autoClear = true;
  };
}
