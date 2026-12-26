import * as T from 'three';

// Reproject the desktop material measurements onto the live collision
// shapes. Unity's Z axis points into the scene. The swatches use Unity
// world-space normals, so turning the camera must not turn the light.
export async function litView(renderer, {stage, lighting}) {
  const scene = new T.Scene();
  const camera = stage.ortho ? new T.OrthographicCamera(-1,1,stage.ortho,-stage.ortho,.1,200) :
    new T.PerspectiveCamera(stage.fov, 1, .1, 200);
  const rgb = c => new T.Color().copy(c).convertSRGBToLinear();
  const sky = new T.Mesh(new T.SphereGeometry(100, 32, 32), new T.ShaderMaterial({
    side:T.BackSide, depthWrite:false,
    uniforms:{sky:{value:rgb(lighting.sky)}, horizon:{value:rgb(lighting.horizon)}},
    vertexShader:`varying float height;
      void main() {
        height = normalize(position).y;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0);
      }`,
    fragmentShader:`uniform vec3 sky, horizon; varying float height;
      void main() {
        gl_FragColor = vec4(mix(horizon, sky, smoothstep(-0.85, 0.65, height)),1.0);
        #include <colorspace_fragment>
      }`,
  }));
  scene.add(sky);
  const light = new T.DirectionalLight(0xffffff, 2);
  const {x,y,z} = lighting.light;
  light.position.set(-x,-y,z).multiplyScalar(40);
  light.castShadow = true;
  light.shadow.camera = new T.OrthographicCamera(-18,18,18,-18,1,80);
  light.shadow.mapSize.set(1024,1024);
  light.shadow.bias = -.0002;
  scene.add(light, new T.AmbientLight(0xffffff, 1));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  const outline = new T.Shape(stage.rim.map(p => new T.Vector2(p.x,p.z)));
  const {profile, depth} = lighting;
  const hull = new T.ExtrudeGeometry(outline, {depth, steps:profile.length-1, bevelEnabled:false});
  const vertices = hull.attributes.position;
  for (let i = 0; i < vertices.count; i++) {
    const layer = Math.round((1-vertices.getZ(i)/depth)*(profile.length-1));
    const scale = profile[layer]/profile[0];
    vertices.setXY(i, vertices.getX(i)*scale, vertices.getY(i)*scale);
  }
  hull.computeVertexNormals();
  const deck = new T.Mesh(hull,
    new T.MeshLambertMaterial({color:rgb(lighting.deck).multiplyScalar(Math.PI/(1-2*y))}));
  deck.rotation.x = -Math.PI/2;
  deck.position.y = stage.rim[0].y - depth;
  deck.receiveShadow = true;
  scene.add(deck);
  const materials = await Promise.all(lighting.surfaces.map(async surface => {
    const response = await new T.TextureLoader().loadAsync('data:image/png;base64,' + surface.response);
    response.wrapS = T.RepeatWrapping;
    response.generateMipmaps = false;
    response.minFilter = T.LinearFilter;
    return new T.ShaderMaterial({uniforms:{response:{value:response}},
      vertexShader:`varying vec3 N; varying vec3 local; varying vec3 eye;
        void main() {
          local = position;
          N = mat3(modelMatrix)*normal;
          vec4 world = modelMatrix * vec4(position,1.0);
          eye = isOrthographic ? vec3(viewMatrix[0].z,viewMatrix[1].z,viewMatrix[2].z) : cameraPosition - world.xyz;
          gl_Position = projectionMatrix * viewMatrix * world;
        }`,
      fragmentShader:`varying vec3 N; varying vec3 local; varying vec3 eye;
        uniform sampler2D response;
        void main() {
          vec3 n = normalize(N);
          vec2 uv = vec2(atan(-n.z,n.x)/6.2831853+0.5/32.0, 0.5+asin(clamp(n.y,-1.,1.))*16./(17.*3.14159265));
          vec3 color = texture2D(response, uv).rgb;
          // A narrow local stripe makes rotation legible after UV averaging.
          color += vec3(0.38)*(1.0-smoothstep(0.035,0.055,abs(local.y)));
          color += vec3(0.42,0.51,0.58)*pow(1.0-max(0.0,dot(n,normalize(eye))),2.0);
          gl_FragColor = vec4(color,1.0);
        }`,
    });
  }));
  const ball = new T.SphereGeometry(1,48,32), gem = new T.OctahedronGeometry(1);
  const marker = new T.Mesh(new T.RingGeometry(1.03,1.13,48), new T.MeshBasicMaterial({color:0xffce77}));
  marker.rotation.x = -Math.PI/2;
  const arrow = new T.Mesh(new T.ConeGeometry(.23,.36,4), marker.material);
  arrow.rotation.z = Math.PI;
  scene.add(marker, arrow);
  const models = new Map();
  return ({entities}, aspect) => {
    const {position:p, rotation:q} = entities.camera;
    camera.position.set(p.x,p.y,-p.z);
    camera.quaternion.set(-q.x,-q.y,q.z,q.w);
    if (stage.ortho) {
      camera.right = stage.ortho * aspect;
      camera.left = -camera.right;
    } else camera.aspect = aspect;
    // Preserve the horizontal field of view on narrower displays.
    camera.zoom = Math.min(1, aspect/1.6);
    camera.updateProjectionMatrix();
    sky.position.copy(camera.position);
    for (const [id, model] of models) if (!entities[id].active || entities[id] !== model.entity) {
      scene.remove(model);
      models.delete(id);
    }
    for (const body of Object.values(entities)) {
      if (!body.active) continue;
      if (!models.has(body.id)) {
        // Spawn order can change across branches. Match the collider shape
        // before using its slot to break ties between similar materials.
        const matches = s => Math.abs(s.trigger-body.trigger)<.01 && Math.abs(s.radius-body.radius)<.01;
        const surfaces = lighting.surfaces;
        const index = surfaces[body.id] && matches(surfaces[body.id]) ? body.id : surfaces.findIndex(s => s.slot !== 0 && matches(s));
        const model = new T.Mesh(body.trigger ? gem : ball, materials[index] ?? materials[0]);
        model.entity = body;
        model.castShadow = true;
        scene.add(model);
        models.set(body.id, model);
      }
      const model = models.get(body.id);
      const {position:p, rotation:q} = body;
      model.position.set(p.x,p.y,-p.z);
      model.quaternion.set(-q.x,-q.y,q.z,q.w);
      model.scale.setScalar(body.radius || .8);
      if (body.controlled) {
        marker.position.set(p.x,stage.rim[0].y+.02,-p.z);
        marker.scale.setScalar(body.radius/.75);
        arrow.position.set(p.x,p.y+body.radius+.55,-p.z);
      }
    }
    renderer.render(scene,camera);
  };
}
