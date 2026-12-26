// Compiled against the player's own managed libraries, never the Unity editor.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using UnityEngine;
using Object = UnityEngine.Object;

public static class Probe {
    [Serializable] class Field {
        public int id;
        public string name, script, kind;
        public float value;
        public Vector3 vector;
        public int[] refs;
    }
    [Serializable] class Iterator {
        public int id, wake, state;
        public string type, owner;
        public string[] intNames, vectorNames;
        public int[] ints;
        public Vector3[] vectors;
    }
    [Serializable] class Entity {
        public int id, parent, constraints, surface = -1;
        public string name, tag, shape;
        public Vector3 position, scale, velocity, angular, center, size;
        public Quaternion rotation;
        public float mass, drag, angularDrag, maxSpin, friction, staticFriction, bounce, radius, fov;
        public Vector3[] rim;
        public bool trigger, active, prefab, gravity, sleeping;
        public string[] components;
    }
    [Serializable] class Scene {
        public float dt, fixedDt, bounceThreshold, contactOffset, h, v;
        public int tick;
        public Vector3 gravity;
        public UnityEngine.Random.State random;
    }
    [Serializable] class Sample {
        public int frame;
        public string type, tag;
        public float observed;
        public Vector3 position, velocity, force;
        public Quaternion rotation;
        public UnityEngine.Random.State random;
    }
    static string Env(string key) { return Environment.GetEnvironmentVariable(key); }
    static readonly string dir = Env("CUT_DIR");
    static readonly int cut = int.Parse(Env("CUT_FRAME"));
    static readonly int extra = int.Parse(Env("CUT_EXTRA"));
    static readonly string route = Env("CUT_INPUT");
    static readonly bool gpu = Env("CUT_GRAPHICS") == "2";
    static readonly bool graphics = gpu || Env("CUT_GRAPHICS") == "1";
    static readonly HashSet<string> cameras = new HashSet<string>((Env("CUT_CAMERAS") ?? "").Split(','));
    static readonly HashSet<string> types = new HashSet<string>(Env("CUT_TYPES").Split(','));
    static int last = -1, frame = -1;
    static float h, v;
    static StreamWriter trace;
    static MonoBehaviour watched;
    static FieldInfo observed;
    static readonly Dictionary<IEnumerator, int> waiting = new Dictionary<IEnumerator, int>();

    public static void Yield(bool more, IEnumerator iterator) {
        if (more) waiting[iterator] = Time.frameCount;
        else waiting.Remove(iterator);
    }

    public static void Begin() {
        Time.captureFramerate = Mathf.RoundToInt(1 / Time.fixedDeltaTime);
        UnityEngine.Random.InitState(int.Parse(Env("CUT_SEED")));
        trace = new StreamWriter(Path.Combine(dir, "trace.jsonl"));
    }

    static int Reference(object value, Queue<GameObject> pending) {
        var go = value as GameObject;
        if (value is Component) go = ((Component)value).gameObject;
        if (!go) return 0;
        pending.Enqueue(go);
        return go.GetInstanceID();
    }

    // Measure support under the balls rather than exporting a Unity mesh.
    static Vector3[] Support(Collider shape) {
        var points = new Vector3[36];
        var origin = shape.bounds.center;
        origin.y = shape.bounds.max.y + 1;
        for (int i = 0; i < points.Length; i++) {
            var direction = Quaternion.Euler(0, i * 360f / points.Length, 0) * Vector3.right;
            float lo = 0, hi = shape.bounds.size.magnitude;
            for (int j = 0; j < 20; j++) {
                var mid = (lo + hi) / 2;
                RaycastHit hit;
                if (shape.Raycast(new Ray(origin + direction * mid, Vector3.down), out hit, 1.01f)) {
                    lo = mid;
                    points[i] = hit.point;
                } else hi = mid;
            }
        }
        return points;
    }

    static void Snapshot() {
        var scene = new Scene { dt = Time.deltaTime, fixedDt = Time.fixedDeltaTime, h = h, v = v, tick = frame - cut,
            bounceThreshold = Physics.bounceThreshold, contactOffset = Physics.defaultContactOffset,
            gravity = Physics.gravity, random = UnityEngine.Random.state };
        var lines = new List<string> { JsonUtility.ToJson(scene) };
        var seen = new HashSet<int>();
        var pending = new Queue<GameObject>();
        foreach (var c in Object.FindObjectsOfType<Collider>()) pending.Enqueue(c.gameObject);
        if (graphics)
            foreach (var r in Object.FindObjectsOfType<MeshRenderer>()) pending.Enqueue(r.gameObject);
        foreach (var c in Object.FindObjectsOfType<MonoBehaviour>())
            if (types.Contains(c.GetType().FullName)) pending.Enqueue(c.gameObject);
        foreach (var camera in Object.FindObjectsOfType<Camera>()) pending.Enqueue(camera.gameObject);
        while (pending.Count > 0) {
            var go = pending.Dequeue();
            if (!seen.Add(go.GetInstanceID())) continue;
            var t = go.transform;
            var e = new Entity { id = go.GetInstanceID(), name = go.name, tag = go.tag,
                position = t.position, rotation = t.rotation, scale = t.lossyScale,
                active = go.activeSelf, prefab = !go.scene.IsValid(), parent = Reference(t.parent, pending) };
            var camera = go.GetComponent<Camera>();
            if (camera) e.fov = camera.fieldOfView;
            if (graphics) e.surface = Visuals.SurfaceId(go, gpu);
            var body = go.GetComponent<Rigidbody>();
            if (body) {
                e.mass = body.mass; e.drag = body.drag; e.angularDrag = body.angularDrag;
                e.velocity = body.velocity; e.angular = body.angularVelocity; e.maxSpin = body.maxAngularVelocity;
                e.constraints = (int)body.constraints; e.gravity = body.useGravity;
                e.sleeping = !e.prefab && e.active && body.IsSleeping();
            }
            var shape = go.GetComponent<Collider>();
            if (shape) {
                e.shape = shape.GetType().Name; e.trigger = shape.isTrigger;
                var mat = shape.sharedMaterial;
                e.friction = mat ? mat.dynamicFriction : 0.6f;
                e.staticFriction = mat ? mat.staticFriction : 0.6f;
                e.bounce = mat ? mat.bounciness : 0;
                var ball = shape as SphereCollider;
                if (ball) { e.radius = ball.radius; e.center = ball.center; }
                var box = shape as BoxCollider;
                if (box) { e.size = box.size; e.center = box.center; }
                var mesh = shape as MeshCollider;
                if (mesh) e.rim = Support(mesh);
            }
            // Fieldless components can still receive physics callbacks.
            var components = Array.FindAll(go.GetComponents<MonoBehaviour>(), c => c && types.Contains(c.GetType().FullName));
            e.components = Array.ConvertAll(components, c => c.GetType().FullName);
            lines.Add(JsonUtility.ToJson(e));
            foreach (var c in components) {
                foreach (var f in c.GetType().GetFields(BindingFlags.Instance | BindingFlags.DeclaredOnly |
                                                      BindingFlags.Public | BindingFlags.NonPublic)) {
                    var field = new Field { id = e.id, script = c.GetType().FullName, name = f.Name, kind = f.FieldType.Name };
                    var value = f.GetValue(c);
                    if (field.script + "." + f.Name == Env("CUT_OBSERVE")) {
                        watched = c;
                        observed = f;
                    }
                    if (f.FieldType.IsPrimitive || f.FieldType.IsEnum) field.value = Convert.ToSingle(value);
                    else if (value is Vector3) field.vector = (Vector3)value;
                    else if (value is IList) {
                        var list = (IList)value;
                        field.refs = new int[list.Count];
                        for (int i = 0; i < list.Count; i++) field.refs[i] = Reference(list[i], pending);
                    } else field.refs = new[] { Reference(value, pending) };
                    lines.Add(JsonUtility.ToJson(field));
                }
            }
        }
        // Preserve iterator locals that survive a yield, including a projectile's
        // original position, which is no longer its current transform.
        foreach (var entry in waiting) {
            var it = entry.Key;
            var type = it.GetType();
            var flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
            var owner = (Component)type.GetField("<>4__this", flags).GetValue(it);
            var duration = (float)typeof(WaitForSeconds).GetField("m_Seconds", flags).GetValue(it.Current);
            var intNames = new List<string>();
            var vectorNames = new List<string>();
            var ints = new List<int>();
            var vectors = new List<Vector3>();
            foreach (var field in type.GetFields(flags)) {
                if (field.Name.StartsWith("<>")) continue;
                if (field.FieldType == typeof(int)) {
                    intNames.Add(field.Name); ints.Add((int)field.GetValue(it));
                } else if (field.FieldType == typeof(Vector3)) {
                    vectorNames.Add(field.Name); vectors.Add((Vector3)field.GetValue(it));
                }
                else throw new NotSupportedException(field.Name);
            }
            lines.Add(JsonUtility.ToJson(new Iterator { id = owner.gameObject.GetInstanceID(),
                type = type.Name, owner = type.DeclaringType.Name,
                state = (int)type.GetField("<>1__state", flags).GetValue(it),
                intNames = intNames.ToArray(), vectorNames = vectorNames.ToArray(),
                ints = ints.ToArray(), vectors = vectors.ToArray(),
                wake = scene.tick + Mathf.FloorToInt(duration / Time.deltaTime) + 1 - (Time.frameCount - entry.Value) }));
        }
        File.WriteAllLines(Path.Combine(dir, frame == cut ? "scene.jsonl" : "extra.jsonl"), lines.ToArray());
        if (graphics && !gpu && frame == cut && extra > 0) Visuals.Capture(dir);
    }

    // A single FixedUpdate is the clock, even if Unity runs several per render.
    public static void Fixed(MonoBehaviour script) {
        last = -1;
        Enter(script);
        if (frame < cut || frame >= cut + route.Length) return;
        var cam = Object.FindObjectOfType<Camera>().transform;
        trace.WriteLine(JsonUtility.ToJson(new Sample { frame = frame - cut, type = "camera",
            position = cam.position, rotation = cam.rotation, observed = Convert.ToSingle(observed.GetValue(watched)) }));
    }
    public static void End(string name) {
        if (trace == null) return;
        trace.WriteLine(JsonUtility.ToJson(new Sample { frame = frame - cut, type = name }));
        trace.Flush();
        Application.Quit();
    }
    public static bool GetKey(KeyCode code) {
        if (frame < cut || frame >= cut + route.Length) return false;
        int key = route[frame - cut] - '0';
        return (key & 1) != 0 && (code == KeyCode.RightArrow || code == KeyCode.D) ||
               (key & 2) != 0 && (code == KeyCode.LeftArrow || code == KeyCode.A);
    }

    // Sample before the first selected Update, after the native physics step.
    public static void Enter(MonoBehaviour script) {
        if (last != Time.frameCount) {
            last = Time.frameCount;
            frame++;
            if (graphics && cameras.Contains((frame-cut).ToString())) Visuals.Reference(dir, frame-cut);
            if (frame == cut || (extra > 0 && frame == cut + extra)) Snapshot();
            if (frame >= cut + route.Length) {
                trace.Close();
                Application.Quit();
                return;
            }
            var key = frame < cut ? 0 : route[frame - cut] - '0';
            h = Axis(h, (key & 1) - ((key >> 1) & 1));
            v = Axis(v, ((key >> 2) & 1) - ((key >> 3) & 1));
        }
        if (frame < cut || frame >= cut + route.Length) return;
        var body = script.GetComponent<Rigidbody>();
        trace.WriteLine(JsonUtility.ToJson(new Sample { frame = frame - cut, type = script.GetType().FullName, tag = script.tag,
            position = script.transform.position, velocity = body ? body.velocity : Vector3.zero,
            rotation = script.transform.rotation, random = UnityEngine.Random.state }));
    }
    static float Axis(float previous, int target) {
        return Mathf.MoveTowards(previous * target < 0 ? 0 : previous, target, 3 * Time.deltaTime);
    }
    public static float GetAxis(string name) { return name == "Horizontal" ? h : v; }
    public static void Force(Rigidbody body, Vector3 force) {
        if (frame >= cut && frame < cut + route.Length)
            trace.WriteLine(JsonUtility.ToJson(new Sample { frame = frame - cut, type = body.tag, force = force }));
        body.AddForce(force);
    }
    // Unity delivers contacts during physics, before the next Update.
    static void Contact(string type, string tag, Vector3 force) {
        if (frame >= cut && frame + 1 < cut + route.Length)
            trace.WriteLine(JsonUtility.ToJson(new Sample { frame = frame + 1 - cut, type = type, tag = tag, force = force }));
    }
    public static void OnTriggerEnter(Collider c) { Contact("trigger", c.tag, Vector3.zero); }
    public static void OnCollisionEnter(Collision c) { Contact("collision", c.gameObject.tag, Vector3.zero); }
    public static void Impulse(Rigidbody body, Vector3 force, ForceMode mode) {
        Contact("impulse", body.tag, force);
        body.AddForce(force, mode);
    }
}
