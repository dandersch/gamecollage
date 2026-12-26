import * as T from 'three';

// The probe samples gamma-space output over the view plane at z = 1.
// Look up the lit and indirect responses independently, then apply the
// shadow from the current simulation and fog at the live fragment depth.
const vertexShader = `
  #include <shadowmap_pars_vertex>
  attribute float face;
  varying float row;
  varying vec3 ray;
  void main() {
    vec4 world = modelMatrix * instanceMatrix * vec4(position, 1.0);
    ray = world.xyz - cameraPosition;
    row = face;
    vDirectionalShadowCoord[0] = directionalShadowMatrix[0] * world;
    gl_Position = projectionMatrix * (viewMatrix * world);
  }`;

const fragmentShader = `
  #include <common>
  #include <packing>
  #include <shadowmap_pars_fragment>
  uniform sampler2D response;
  uniform float gain;
  uniform vec2 plane;
  uniform vec3 haze;
  uniform float density;
  varying float row;
  varying vec3 ray;
  void main() {
    vec2 uv = clamp(0.5 + ray.xy / (-plane * ray.z), 0.006, 0.994);
    uv = (uv + vec2(0.0, row)) / vec2(2.0, 6.0);
    vec3 indirect = texture2D(response, uv).rgb;
    vec3 lit = texture2D(response, uv + vec2(0.5, 0.0)).rgb;
    DirectionalLightShadow sun = directionalLightShadows[0];
    float visibility = getShadow(directionalShadowMap[0], sun.shadowMapSize,
      sun.shadowIntensity, sun.shadowBias, sun.shadowRadius, vDirectionalShadowCoord[0]);
    float depth = max(0.0, (2.0 * gl_FragCoord.z - 1.0) / gl_FragCoord.w);
    gl_FragColor = vec4(mix(haze, gain * mix(indirect, lit, visibility), exp(-density * depth)), 1.0);
  }`;

export async function capturedView(renderer, {graphics:g, snapshot}) {
  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(snapshot.entities[g.camera].fov, 1, g.near, g.far);
  scene.background = new T.Color().copy(g.background).convertSRGBToLinear();
  const light = new T.DirectionalLight();
  scene.add(light, light.target);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  light.castShadow = true;
  const range = g.shadowDistance;
  // Focus the single shadow map on the near part of the course.
  const span = range / 8;
  light.shadow.camera = new T.OrthographicCamera(-span, span, span, -span, .1, 2*range);
  light.shadow.mapSize.set(2048, 2048);
  light.shadow.intensity = g.shadowStrength;
  light.shadow.bias = -.00005;
  const direction = new T.Vector3(-g.light.x,-g.light.y,g.light.z);
  const meshes = g.meshes.map(({vertices, faces, triangles}) => {
    const mesh = new T.BufferGeometry();
    // Flipping Unity Z also reverses triangle winding.
    mesh.setAttribute('position', new T.Float32BufferAttribute(vertices.flatMap(p => [p.x,p.y,-p.z]), 3));
    mesh.setAttribute('face', new T.Float32BufferAttribute(faces, 1));
    mesh.setIndex(triangles.slice().reverse());
    return mesh;
  });
  const plane = new T.Vector2(3, 2 * Math.tan(T.MathUtils.degToRad(camera.fov / 2)));
  const batches = await Promise.all(g.surfaces.map(async ({mesh, atlas, gain}, index) => {
    const response = await new T.TextureLoader().loadAsync('data:image/png;base64,' + atlas);
    response.generateMipmaps = false; response.minFilter = T.LinearFilter;
    const material = new T.ShaderMaterial({vertexShader, fragmentShader, lights:true, uniforms:{
      ...T.UniformsUtils.clone(T.UniformsLib.lights), response:{value:response}, gain:{value:gain}, plane:{value:plane},
      haze:{value:new T.Color().copy(g.fog)}, density:{value:g.density},
    }});
    const count = Object.values(snapshot.entities).filter(e => e.surface === index).length;
    const batch = new T.InstancedMesh(meshes[mesh], material, count);
    batch.castShadow = batch.receiveShadow = true;
    batch.frustumCulled = false;
    scene.add(batch);
    return batch;
  }));
  const pose = new T.Object3D();
  return ({entities}, aspect) => {
    const {position:p, rotation:q} = entities[g.camera];
    camera.position.set(p.x,p.y,-p.z);
    camera.quaternion.set(-q.x,-q.y,q.z,q.w);
    camera.aspect = aspect; camera.updateProjectionMatrix();
    light.target.position.copy(camera.position).addScaledVector(camera.getWorldDirection(pose.position), span);
    light.position.copy(light.target.position).addScaledVector(direction, range);
    for (const batch of batches) batch.count = 0;
    for (const e of Object.values(entities)) {
      const batch = batches[e.surface];
      if (!batch || !e.active || e.prefab) continue;
      const {position:p, rotation:q} = e;
      pose.position.set(p.x,p.y,-p.z); pose.quaternion.set(-q.x,-q.y,q.z,q.w);
      pose.scale.copy(e.scale);
      // Clipping the course's 100,000-unit box across the eye plane loses
      // depth precision in WebGL. Trim only the part behind the camera.
      if (e.shape === 'BoxCollider' && e.scale.z > camera.far && q.w === 1 && camera.quaternion.w === 1) {
        const front = pose.position.z - e.scale.z/2;
        const back = Math.min(pose.position.z + e.scale.z/2, camera.position.z + 1);
        if (back <= front) continue;
        pose.position.z = (back + front)/2;
        pose.scale.z = back - front;
      }
      pose.updateMatrix();
      batch.setMatrixAt(batch.count++, pose.matrix);
    }
    for (const batch of batches) batch.instanceMatrix.needsUpdate = true;
    renderer.render(scene, camera);
  };
}
