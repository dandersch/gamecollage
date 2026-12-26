// PhysX WebIDL borrows the returned poses and velocities. Copy their scalar
// components before another call can reuse the same Wasm storage.
const xyz = ({x, y, z}) => ({x, y, z});

export function createPhysics(P) {
  const foundation = P.CreateFoundation(P.PHYSICS_VERSION, new P.PxDefaultAllocator(), new P.PxDefaultErrorCallback());
  const scale = new P.PxTolerancesScale();
  const sdk = P.CreatePhysics(P.PHYSICS_VERSION, foundation, scale);
  const dispatcher = P.DefaultCpuDispatcherCreate(0);
  const temp = new P.PxVec3(0, 0, 0);
  function vec({x, y, z}) {
    temp.x = x; temp.y = y; temp.z = z;
    return temp;
  }
  const flags = P.PxPairFlagEnum;
  const filter = new P.PassThroughFilterShaderImpl();
  filter.filterShader = (_, triggerA, a1, a2, a3, attr, triggerB) => {
    filter.outputPairFlags = triggerA || triggerB ? flags.eTRIGGER_DEFAULT :
      flags.eCONTACT_DEFAULT | flags.eNOTIFY_TOUCH_FOUND | flags.eNOTIFY_TOUCH_LOST;
    return P.PxFilterFlagEnum.eDEFAULT;
  };

  function platform(rim) {
    const points = new P.PxArray_PxVec3(), triangles = new P.PxArray_PxU32();
    const desc = new P.PxTriangleMeshDesc(), params = new P.PxCookingParams(scale);
    const y = rim.reduce((sum, p) => sum + p.y, 0) / rim.length;
    points.pushBack(vec({x: 0, y, z: 0}));
    rim.forEach((p, i) => {
      points.pushBack(vec({...p, y}));
      triangles.pushBack(0); triangles.pushBack(i + 1); triangles.pushBack((i + 1) % rim.length + 1);
    });
    Object.assign(desc.points, {data: points.begin(), count: points.size(), stride: 12});
    Object.assign(desc.triangles, {data: triangles.begin(), count: rim.length, stride: 12});
    const mesh = P.CreateTriangleMesh(params, desc);
    for (const obj of [points, triangles, desc, params]) P.destroy(obj);
    return mesh;
  }

  return state => {
    const ids = new Map(), bodies = new Map();
    const events = new P.PxSimulationEventCallbackImpl();
    const touching = new Set(state.touching);
    let contacts;
    function enter(type, actorA, actorB, found) {
      const a = ids.get(actorA.ptr), b = ids.get(actorB.ptr);
      if (a == null || b == null) return;
      const pair = [a, b].sort().join(':');
      if (found) {
        if (!touching.has(pair)) contacts.push([type, a, b]);
        touching.add(pair);
      } else touching.delete(pair);
    }
    events.onContact = (header, ptr) => {
      const pair = P.wrapPointer(header, P.PxContactPairHeader);
      const event = P.wrapPointer(ptr, P.PxContactPair).events;
      enter('OnCollisionEnter', pair.get_actors(0), pair.get_actors(1), event.isSet(flags.eNOTIFY_TOUCH_FOUND));
    };
    events.onTrigger = (ptr, count) => {
      for (let i = 0; i < count; i++) {
        const pair = P.getTriggerPairAt(ptr, i);
        enter('OnTriggerEnter', pair.triggerActor, pair.otherActor, pair.status === flags.eNOTIFY_TOUCH_FOUND);
      }
    };
    events.onWake = events.onSleep = events.onConstraintBreak = () => {};
    const desc = new P.PxSceneDesc(scale);
    desc.gravity = vec(state.gravity);
    desc.cpuDispatcher = dispatcher;
    desc.simulationEventCallback = events;
    P.setupPassThroughFilterShader(desc, filter);
    const scene = sdk.createScene(desc);
    P.destroy(desc);
    scene.setBounceThresholdVelocity(state.bounceThreshold);

    function add(e) {
      const pose = new P.PxTransform(P.PxIDENTITYEnum.PxIdentity);
      let geometry, mesh;
      if (e.rim.length) {
        mesh = platform(e.rim);
        geometry = new P.PxTriangleMeshGeometry(mesh);
      } else {
        pose.p = vec(e.position);
        Object.assign(pose.q, e.rotation);
        geometry = e.radius ? new P.PxSphereGeometry(e.radius * e.scale.x) :
          new P.PxBoxGeometry(...['x','y','z'].map(k => e.size[k] * e.scale[k] / 2));
      }
      const actor = e.mass ? sdk.createRigidDynamic(pose) : sdk.createRigidStatic(pose);
      // Older PhysX applied the full friction limit at each of the two
      // anchors on a flat box contact. PhysX 5 shares it between them.
      const anchors = state.legacyPatchFriction && e.shape === 'BoxCollider' ? 2 : 1;
      const mat = sdk.createMaterial(e.staticFriction * anchors, e.friction * anchors, e.bounce);
      const bits = new P.PxShapeFlags(e.trigger ? P.PxShapeFlagEnum.eTRIGGER_SHAPE : P.PxShapeFlagEnum.eSIMULATION_SHAPE);
      const shape = sdk.createShape(geometry, mat, true, bits);
      const data = new P.PxFilterData(+e.trigger, 0, 0, 0);
      shape.setSimulationFilterData(data);
      shape.setContactOffset(state.contactOffset);
      actor.attachShape(shape);
      shape.release(); mat.release(); mesh?.release();
      for (const obj of [geometry, pose, bits, data]) P.destroy(obj);
      if (e.mass) {
        actor.setActorFlag(P.PxActorFlagEnum.eDISABLE_GRAVITY, !e.gravity);
        const locks = new P.PxRigidDynamicLockFlags(e.constraints >> 1);
        actor.setRigidDynamicLockFlags(locks);
        P.destroy(locks);
        actor.setLinearDamping(e.drag);
        actor.setAngularDamping(e.angularDrag);
        actor.setMaxAngularVelocity(e.maxSpin);
        actor.setSolverIterationCounts(6, 1);
        actor.setLinearVelocity(vec(e.velocity));
        actor.setAngularVelocity(vec(e.angular));
        P.PxRigidBodyExt.prototype.setMassAndUpdateInertia(actor, e.mass);
        // A fully frozen body must not exchange torque with the ground
        // during contact solving, before the velocity locks take effect.
        if ((e.constraints & 112) === 112) actor.setMassSpaceInertiaTensor(vec({x:0, y:0, z:0}));
      }
      ids.set(actor.ptr, e.id);
      bodies.set(e.id, {actor, mass: e.mass, size: e.scale.x});
      scene.addActor(actor);
      if (e.sleeping) actor.putToSleep();
    }
    function remove(id) {
      const {actor} = bodies.get(id);
      ids.delete(actor.ptr);
      for (const pair of touching) if (pair.split(':').includes(String(id))) touching.delete(pair);
      actor.release();
      bodies.delete(id);
    }
    function simulate(objects, forces) {
      contacts = [];
      for (const [id, body] of bodies) {
        const e = state.entities[id];
        if (!e?.active || body.mass !== e.mass || body.size !== e.scale.x) remove(id);
      }
      for (const e of objects) {
        if (!e.shape) continue;
        if (!bodies.has(e.id)) add(e);
        if (e.trigger) {
          const {actor} = bodies.get(e.id), pose = actor.getGlobalPose();
          Object.assign(pose.q, {x: 0, y: Math.sin(e.yaw/2), z: 0, w: Math.cos(e.yaw/2)});
          actor.setGlobalPose(pose);
        }
      }
      for (const {id, force, mode} of forces) {
        if (force.x || force.y || force.z) bodies.get(id)?.actor.addForce(vec(force), mode);
      }
      scene.simulate(state.fixedDt);
      scene.fetchResults(true);
      for (const [id, {actor, mass}] of bodies) {
        if (!mass) continue;
        const e = state.entities[id];
        const asleep = actor.isSleeping();
        if (asleep && e.sleeping) continue;
        e.sleeping = asleep;
        const pose = actor.getGlobalPose();
        e.position = xyz(pose.p);
        e.rotation = {...xyz(pose.q), w: pose.q.w};
        e.velocity = xyz(actor.getLinearVelocity());
        e.angular = xyz(actor.getAngularVelocity());
      }
      state.touching = [...touching];
      return contacts;
    }
    return {simulate, dispose() {
      for (const id of bodies.keys()) remove(id);
      scene.release();
      P.destroy(events);
    }};
  };
}
