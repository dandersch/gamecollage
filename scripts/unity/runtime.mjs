import {bind} from './cil.mjs';

const f = Math.fround;
const vec = (x, y, z) => ({x: f(x), y: f(y), z: f(z)});
const sub = (a, b) => vec(a.x - b.x, a.y - b.y, a.z - b.z);
const div = (a, n) => vec(a.x / n, a.y / n, a.z / n);
const length = v => f(Math.sqrt(f(f(f(v.x*v.x) + f(v.y*v.y)) + f(v.z*v.z))));
const identity = id => id;

function random(s) {
  const t = s.s0 ^ (s.s0 << 11);
  s.s0 = s.s1; s.s1 = s.s2; s.s2 = s.s3;
  s.s3 = s.s3 ^ (s.s3 >>> 19) ^ t ^ (t >>> 8);
  return s.s3 >>> 0;
}

function axis(value, target, dt) {
  if (value * target < 0) value = 0;
  const delta = f(3 * dt);
  return Math.abs(target - value) <= delta ? target : f(value + Math.sign(target - value) * delta);
}

export function restore({methods, snapshot, order, update}, physics, sound = () => {}) {
  const state = structuredClone(snapshot);
  const {entities, dt} = state;
  const active = () => Object.values(entities).filter(e => e.active && !e.prefab);
  const tagged = tag => active().filter(e => e.tag === tag).map(e => e.id);
  const compare = (id, tag) => entities[id].tag === tag;
  const component = name => active().find(e => e.scripts[name])?.id;
  let keys = 0;
  const world = physics(state);
  const invoke = bind(methods, entities, {
    'Object..ctor': () => {},
    'WaitForSeconds..ctor': seconds => Math.floor(seconds / dt) + 1,
    'MonoBehaviour.StartCoroutine': (_, iterator) => resume(iterator),
    'Time.get_deltaTime': () => dt,
    'Input.GetKey': code => !!(keys & ({275:1, 276:2, 100:1, 97:2}[code] ?? 0)),
    'Input.GetAxis': name => name === 'Horizontal' ? state.h : state.v,
    'Input.GetKeyDown': () => false, // Pause belongs to the outer player.
    'Pause.PauseAndUnpause': () => {},
    'Component.get_transform': identity, 'GameObject.get_transform': identity,
    'Component.GetComponent': identity, 'GameObject.GetComponent': identity,
    'Component.get_gameObject': identity, 'Collision.get_gameObject': identity,
    'Collision.get_collider': identity,
    'Component.get_tag': id => entities[id].tag,
    'Behaviour.get_enabled': id => !entities[id].disabled,
    'Behaviour.set_enabled': (id, value) => entities[id].disabled = !value,
    'Component.CompareTag': compare, 'GameObject.CompareTag': compare,
    'GameObject.Find': name => active().find(e => e.name === name)?.id ?? 0,
    'GameObject.FindWithTag': tag => tagged(tag)[0] ?? 0,
    'GameObject.FindGameObjectsWithTag': tagged,
    'GameObject.SetActive': (id, value) => {
      const e = entities[id];
      if (value && !e.active && !e.started) e.fresh = true;
      e.active = !!value;
      if (!value && e.mass) e.velocity = e.angular = vec(0, 0, 0);
    },
    'Object.op_Inequality': (a, b) => entities[a] !== entities[b],
    'Object.Destroy': id => delete entities[id],
    'Object.Instantiate': (prefab, position, rotation) => {
      const id = state.nextId--;
      entities[id] = {...structuredClone(entities[prefab]), id, position, rotation, prefab: false, fresh: true};
      return id;
    },
    'Transform.get_position': id => entities[id].position,
    'Transform.set_position': (id, value) => entities[id].position = value,
    'Transform.LookAt': (id, target) => entities[id].lookAt = entities[target].position,
    'Transform.get_rotation': id => entities[id].rotation,
    'Transform.get_localScale': id => entities[id].scale,
    'Transform.set_localScale': (id, value) => entities[id].scale = value,
    'Transform.set_localEulerAngles': (id, v) => entities[id].yaw = v.y * Math.PI / 180,
    'Transform.Rotate': (id, up, degrees) => {
      if (up.y !== 1) throw Error('Only yaw rotations are supported');
      entities[id].yaw += degrees * Math.PI / 180;
    },
    'Transform.get_forward': id => {
      const {mass, rotation: {x, y, z, w}, yaw} = entities[id];
      return mass ? vec(2*(x*z + w*y), 2*(y*z - w*x), 1 - 2*(x*x + y*y)) : vec(Math.sin(yaw), 0, Math.cos(yaw));
    },
    'Vector3..ctor': (...args) => {
      if (args.length === 3) return vec(...args);
      args[0].value = vec(...args.slice(1));
    },
    'Vector3.get_up': () => vec(0, 1, 0),
    'Vector3.Lerp': (a, b, t) => {
      t = Math.max(0, Math.min(1, t));
      return vec(a.x+(b.x-a.x)*t, a.y+(b.y-a.y)*t, a.z+(b.z-a.z)*t);
    },
    'Vector3.op_Multiply': (v, n) => vec(v.x*n, v.y*n, v.z*n),
    'Vector3.op_Division': div,
    'Vector3.op_Addition': (a, b) => vec(a.x + b.x, a.y + b.y, a.z + b.z),
    'Vector3.op_Subtraction': sub,
    'Vector3.op_Equality': (a, b) => length(sub(a, b)) < 1e-5,
    'Vector3.Distance': (a, b) => length(sub(a, b)),
    'Vector3.get_normalized': ({value}) => {
      const n = length(value);
      return n > 1e-5 ? div(value, n) : vec(0, 0, 0);
    },
    'Rigidbody.AddForce': (id, ...args) => {
      const force = args.length >= 3 ? vec(...args.splice(0, 3)) : args.shift();
      state.forces.push({id, force, mode:args[0] ?? 0});
    },
    'Rigidbody.get_velocity': id => entities[id].velocity,
    'Rigidbody.get_position': id => entities[id].position,
    'Rigidbody.set_mass': (id, mass) => entities[id].mass = mass,
    'Rigidbody.set_constraints': (id, flags) => entities[id].constraints = flags,
    'Random.Range.Int32': (lo, hi) => lo + random(state.random) % (hi - lo),
    'Random.Range.Single': (lo, hi) => {
      const t = f((random(state.random) & 0x7fffff) / 0x7fffff);
      return f(f(lo * t) + f(hi * f(1 - t)));
    },
    'List`1..ctor': values => [...values],
    'List`1.GetEnumerator': list => ({list, i: -1}),
    'Enumerator.MoveNext': ({value}) => ++value.i < value.list.length,
    'Enumerator.get_Current': ({value}) => value.list[value.i],
    'IDisposable.Dispose': () => {},
    'List`1.Add': (list, value) => list.push(value),
    'List`1.Remove': (list, value) => {
      const i = list.indexOf(value);
      if (i < 0) return false;
      list.splice(i, 1);
      return true;
    },
    'Int32.ToString': String, 'String.Concat': (a, b) => a + b,
    'String.op_Inequality': (a, b) => a !== b,
    'Debug.Log': () => {},
    'Text.set_text': (id, text) => entities[id].text = text,
    'TMP_Text.set_text': (id, text) => entities[id].text = text,
    'Renderer.set_material': () => {},
    'BaseSoundController.Instance': 1,
    'BaseSoundController.PlaySoundByIndex': (_, index) => sound(index),
    'GameOver.ShowGameInfo': (_, wave) => state.over = wave,
    // Kapara ends each cut at the call into the scene manager. Its own
    // collision, fall and finish scripts decide when to call it.
    'GameData.<Instance>k__BackingField': component('GameData'),
    'Object.FindObjectOfType': () => component('FollowPlayer'),
    'Extensions.ToIntegerString': value => value.toFixed(0),
    'AudioManager.get_Instance': () => 1,
    'AudioManager.Play': (_, name) => sound(name === 'ExplosionSound' ? 7 : 6),
    'AudioManager.StopAllPlayingSounds': () => {},
    'GameManager.Get': () => 1,
    'GameManager.get_GameHasEnded': () => !!state.over,
    'GameManager.EndGame': () => state.over = 'lost',
    'GameManager.CompleteLevel': () => state.over = 'won',
  });

  function resume(iterator) {
    if (invoke(iterator.type + '.MoveNext', iterator)) {
      iterator.wake = state.tick + iterator.scripts[iterator.type]['<>2__current'];
      state.waiting.push(iterator);
    }
    return iterator;
  }
  function dispatch(e, event, ...args) {
    for (const script of Object.keys(e.scripts)) {
      const key = `${script}.${event}`;
      if (methods[key]) invoke(key, e.id, ...args);
    }
  }
  function step(mask) {
    if (state.over) return;
    keys = mask;
    state.h = axis(state.h, (mask & 1) - (mask >> 1 & 1), dt);
    state.v = axis(state.v, (mask >> 2 & 1) - (mask >> 3 & 1), dt);
    run(order.before);
    if (state.over) return;
    const due = state.waiting.filter(it => it.wake <= state.tick);
    state.waiting = state.waiting.filter(it => it.wake > state.tick);
    due.forEach(resume);
    for (const e of active()) if (e.fresh) {
      dispatch(e, 'Start');
      e.started = true;
      delete e.fresh;
    }
    const contacts = world.simulate(active(), state.forces);
    state.forces = [];
    state.tick++;
    for (const [event, a, b] of contacts) {
      if (entities[a] && entities[b]) dispatch(entities[a], event, b);
      if (entities[b] && entities[a]) dispatch(entities[b], event, a);
    }
    if (!state.over && order.after.length) run(order.after);
  }
  function run(scripts) {
    const objects = active();
    for (const script of scripts) {
      for (const e of objects) if (e.scripts[script] && !e.disabled) invoke(`${script}.${update}`, e.id);
    }
  }
  return {state, step, dispose: world.dispose};
}
