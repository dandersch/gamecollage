import {Frustum, Matrix4, Quaternion, Sphere, Vector3} from 'three';
import {linkProgram} from '../native/gl.mjs';
import {replay} from '../native/replay.mjs';

// Unity's built-in forward renderer, with a translating follow camera.
// Preserve the desktop render targets, shaders, lighting and material inputs.
// Rebuild the visible sets (including each shadow cascade) on every render.
export async function gpuView({gpu, snapshot}) {
  const stream = new Blob([Uint8Array.fromBase64(gpu)]).stream().pipeThrough(new DecompressionStream('gzip'));
  const {frames:[frame], blobs, camera, batches} = await new Response(stream).json();
  const canvas = Object.assign(document.createElement('canvas'), {width:frame.width, height:frame.height});
  canvas.style.objectFit = 'cover';
  const gl = canvas.getContext('webgl2', {antialias:false, alpha:false});
  if (!gl) throw Error('This cut needs WebGL 2');
  const matrix = name => `hlslcc_mtx4x4unity_${name}[0]`;
  const model = matrix('ObjectToWorld'), inverse = matrix('WorldToObject'), vp = matrix('MatrixVP');
  const matrices = new Matrix4(), rotation = new Quaternion(), frustum = new Frustum();
  const eye = new Vector3(), delta = new Vector3(), shift = new Matrix4();
  const objects = new Map();
  const bindings = new Map();
  let i = 0;
  for (const cmd of frame.commands) {
    if (cmd[0] !== 'draw') continue;
    const surface = batches[i++], original = cmd[7], u = structuredClone(original);
    // Always start from the cut's matrices, even when switching between
    // two saved worlds or rendering an earlier simulation tick.
    function translate(name, stride) {
      if (!original[name]) return;
      for (let j = 0; j < original[name].length; j += stride) {
        for (let k = 0; k < 3; k++) u[name][j+k] = original[name][j+k] + delta.getComponent(k);
      }
    }
    function moveView(name) {
      for (let j = 0; j < original[name].length; j += 16)
        matrices.fromArray(original[name], j).multiply(shift).toArray(u[name], j);
    }
    if (surface === null) {
      if (!u[matrix('WorldToShadow')]) continue; // final color conversion
      bindings.set(cmd, submit => {
        eye.toArray(u[matrix('CameraToWorld')], 12);
        translate('unity_ShadowSplitSpheres[0]', 4);
        moveView(matrix('WorldToShadow'));
        submit(u);
      });
    } else bindings.set(cmd, submit => {
      moveView(vp);
      frustum.setFromProjectionMatrix(matrices);
      translate('_WorldSpaceCameraPos', 3);
      translate('unity_ShadowFadeCenterAndType', 4);
      for (const object of objects.values()) {
        if (!object.visible || (surface !== 'casters' && object.surface !== surface)) continue;
        if (!frustum.intersectsSphere(object.bounds)) continue;
        u[model] = object.world.elements;
        u[inverse] = object.normal;
        submit(u);
      }
    });
  }
  const player = replay(gl, frame, blobs.map(s => Uint8Array.fromBase64(s)), linkProgram, bindings);
  for (const e of Object.values(snapshot.entities)) {
    if (e.surface < 0 || e.prefab) continue;
    objects.set(e.id, {surface:e.surface, bounds:new Sphere(), world:new Matrix4(), normal:new Float32Array(12)});
  }
  function draw({entities}) {
    eye.copy(entities[camera].position);
    delta.subVectors(eye, snapshot.entities[camera].position);
    shift.makeTranslation(-delta.x, -delta.y, -delta.z);
    for (const [id, object] of objects) {
      const e = entities[id];
      object.visible = e?.active;
      if (!object.visible) continue;
      const {world, normal, bounds} = object;
      bounds.center.copy(e.position);
      bounds.radius = .5 * Math.hypot(e.scale.x, e.scale.y, e.scale.z);
      world.compose(e.position, rotation.copy(e.rotation), e.scale);
      // Only the first three columns of the inverse are active in these shaders.
      const elements = matrices.copy(world).invert().elements;
      for (let j = 0; j < normal.length; j++) normal[j] = elements[j];
    }
    player.render();
  }
  draw.canvas = canvas;
  return draw;
}
