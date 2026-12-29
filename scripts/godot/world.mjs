// Godot and Three use the same right-handed axes. Godot packs a Transform3D
// as three basis columns and the origin; its front faces wind clockwise.
import * as T from 'three';
import {openFrame} from '../native/gl.mjs';

function transform(matrix, data, i) {
  return matrix.set(
    data[i], data[i+3], data[i+6], data[i+9],
    data[i+1], data[i+4], data[i+7], data[i+10],
    data[i+2], data[i+5], data[i+8], data[i+11],
    0, 0, 0, 1);
}

function place(object, data, i = 0) {
  object.matrixAutoUpdate = false;
  transform(object.matrix, data, i);
  object.matrixWorldNeedsUpdate = true;
  object.visible = !!(data[i] || data[i+1] || data[i+2]);
}

function geometry(buffers) {
  const mesh = new T.BufferGeometry();
  const [position, normal, uv, indices] = buffers.map((s,i) => {
    const bytes = Uint8Array.from(atob(s), c => c.charCodeAt(0));
    return i === 3 ? new Uint32Array(bytes.buffer) : new Float32Array(bytes.buffer);
  });
  const faces = indices.length ? indices : Uint32Array.from({length:position.length/3}, (_, i) => i);
  for (let i = 0; i < faces.length; i += 3) [faces[i], faces[i+1]] = [faces[i+1], faces[i]];
  mesh.setAttribute('position', new T.BufferAttribute(position, 3));
  mesh.setIndex(new T.BufferAttribute(faces, 1));
  if (normal.length) mesh.setAttribute('normal', new T.BufferAttribute(normal, 3));
  else mesh.computeVertexNormals();
  if (uv.length) mesh.setAttribute('uv', new T.BufferAttribute(uv, 2));
  return mesh;
}

// Keep the opening view in the captured passes. Express each model in its
// coordinate system so even static batches follow a turning camera.
async function intercepted(stage) {
  const {canvas, frame, bindings, compile, eyeSlot = 18, eye, camera:initial, zoom,
    viewBlock, directions = []} = await openFrame(stage.gpu);
  const batches = new Map();
  // The exported interval may start after the graphics capture.
  const opening = initial ? new T.Matrix4().fromArray(initial) :
    transform(new T.Matrix4(), stage.frame, eyeSlot-9).setPosition(...eye);
  const shift = new T.Matrix4();
  const camera = new T.Matrix4(), relative = new T.Matrix4(), model = new T.Matrix4();
  let pose, i = 0, ratio = 1;
  for (const cmd of frame.commands) {
    if (cmd[0] !== 'draw') continue;
    const binding = bindings[i++];
    if (!binding) continue;
    const [name, slot, scale] = binding;
    const uniforms = {...cmd[7], [name]:model.elements};
    const space = viewBlock === undefined || cmd[8]?.some(([, id]) => id === viewBlock) ? relative : shift;
    if (scale) uniforms[scale] = cmd[7][scale].slice();
    batches.set(cmd, submit => {
      if (slot === 'sky') {
        model.copy(camera).setPosition(0, 0, 0);
        if (scale) for (const j of [1,3]) uniforms[scale][j] = cmd[7][scale][j] * ratio;
      } else {
        if (slot === null) model.fromArray(cmd[7][name]);
        else {
          if (!(pose[slot] || pose[slot+1] || pose[slot+2])) return;
          transform(model, pose, slot);
        }
        model.premultiply(space);
      }
      submit(uniforms);
    });
  }
  const player = compile(batches);
  function draw(state) {
    pose = state.pose;
    transform(camera, pose, eyeSlot-9);
    relative.copy(camera).invert().premultiply(opening);
    // The shadow atlas stays aligned with the world. Rotate its sampling
    // axes and the directional lights into the new camera's coordinates.
    shift.makeTranslation(...[0,1,2].map(j => opening.elements[12+j] - pose[eyeSlot+j]));
    for (const [block, offset, stride, [x,y,z]] of directions) for (let j = 0; j < 3; j++) {
      const a = eyeSlot - 9 + 3*j;
      player.uniformFloat(block, offset+j*stride, x*pose[a] + y*pose[a+1] + z*pose[a+2]);
    }
    if (zoom) {
      ratio = 1 / (Math.abs(zoom.scale[1]) * Math.tan(pose[zoom.slot] * Math.PI/360));
      zoom.scale.forEach((scale, j) => {
        player.uniformFloat(zoom.block, zoom.offset + 20*j, scale * ratio);
        for (const offset of zoom.inverse) player.uniformFloat(zoom.block, offset + 20*j, 1 / (scale * ratio));
      });
    }
    player.render();
  }
  draw.canvas = canvas;
  return draw;
}

export async function worldView(renderer, stage) {
  if (stage.gpu) return intercepted(stage);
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
  } else if (stage.zenith) {
    const top = new T.Color('#' + stage.zenith), horizon = new T.Color('#' + stage.background);
    const pixels = new Uint8Array(256*4);
    for (let i = 0; i < 256; ++i) {
      const elevation = Math.max(0, i/255*2-1);
      const color = horizon.clone().lerp(top, Math.sqrt(elevation));
      color.multiply(new T.Color(.96, 1.21, 1.36)).convertLinearToSRGB();
      pixels.set([color.r*255, color.g*255, color.b*255, 255], i*4);
    }
    world.background = new T.DataTexture(pixels, 1, 256);
    world.background.colorSpace = T.SRGBColorSpace;
    world.background.mapping = T.EquirectangularReflectionMapping;
    world.background.needsUpdate = true;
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
  const ambient = new T.AmbientLight('#' + stage.ambient, stage.weapons ? 5 : stage.zenith ? .75 : 3);
  const fill = new T.DirectionalLight(stage.weapons ? 0xf6edff : 0xe1edff, stage.weapons ? 4.5 : stage.zenith ? 1 : 3);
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
    if (part.triplanar) {
      // Bake the dominant local projection once. Exact on box faces;
      // rounded edges would need a three-way blend in the fragment shader.
      const [sx,sy,sz,ox,oy,oz] = part.triplanar;
      const {position:p, normal:n} = node.geometry.attributes;
      const uv = new T.BufferAttribute(new Float32Array(p.count*2), 2);
      for (let i = 0; i < p.count; ++i) {
        const x = p.getX(i)*sx + ox, y = p.getY(i)*sy + oy, z = p.getZ(i)*sz + oz;
        const a = Math.abs(n.getX(i)), b = Math.abs(n.getY(i)), c = Math.abs(n.getZ(i));
        if (a > b && a > c) uv.setXY(i, -z, -y);
        else uv.setXY(i, x, b > c ? z : -y);
      }
      node.geometry = node.geometry.clone().setAttribute('uv', uv);
      const map = node.material.map;
      map.wrapS = map.wrapT = T.RepeatWrapping;
      map.minFilter = T.LinearMipmapLinearFilter;
      map.magFilter = T.LinearFilter;
      map.anisotropy = renderer.capabilities.getMaxAnisotropy();
    }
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
    return camera; // Project world markers through the level, not the weapon viewport.
  };
}
