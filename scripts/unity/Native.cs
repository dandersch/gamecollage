// Observe movement, colliders and the camera without game type or tag names.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.SceneManagement;

public static partial class Probe {
    [DllImport("checkpoint")] static extern void arm(IntPtr slot, IntPtr input, IntPtr observe);
    static Component reader, actionReader;
    static Camera eye;
    static Collider ground;
    const int Stride = 12;
    static int CueOffset, Words;
    static Collider[] shapes;
    static int count;
    static float h, v;
    static int origin, fixedSteps, updates, lateSteps;
    static int pass;
    static int frame;
#if !DISCOVER
    static readonly int action = int.Parse(Environment.GetEnvironmentVariable("CUT_SPACE") ?? "-1");
#endif
    static AudioClip[] clips;
    static int[] cueIds;
    static float[] durations;
    static readonly float[] cues = new float[32 * 3];
    static int used;

#if !ROCKET
    [Serializable] class Stage {
#if VECTOR
        public Vector3[] bodies = Array.ConvertAll(actors, b => b.position);
        public bool view = eye != null;
#elif !MEMORY_POSES
        public float fov = eye.fieldOfView;
        public float ortho = eye.orthographic ? eye.orthographicSize : 0;
        public Vector3[] rim = Support(ground);
        public Vector3 size = ground.bounds.size;
        public Vector3 center = ground.bounds.center;
        public Vector3[] bodies = Array.ConvertAll(shapes, s => s ? s.bounds.size : Vector3.zero);
#endif
        public float[] durations = Probe.durations;
        public float[] frame = new float[Words];
    }
#endif

    public static void Begin() {
        Time.captureFramerate = Mathf.RoundToInt(1 / Time.fixedDeltaTime);
        UnityEngine.Random.InitState(int.Parse(Environment.GetEnvironmentVariable("CUT_SEED")));
        shapes = null;
        clips = null;
        used = 0;
        reader = null;
        frame = 0;
#if DISCOVER
        polled = 0;
        if (Environment.GetEnvironmentVariable("CUT_SCOUT") != null) {
            new GameObject().AddComponent<Scout>();
            return;
        }
#endif
#if WORLD
        if (Environment.GetEnvironmentVariable("CUT_WORLD") != null) {
            UnityEngine.Rendering.OnDemandRendering.renderFrameInterval = 100;
            new GameObject().AddComponent<World>();
            return;
        }
#endif
#if ROCKET
        Flight();
#endif
        new GameObject().AddComponent<Cut>();
    }

#if DISCOVER
    static Action enter;
    static int polled;
    static bool button;
    // The disposable profile starts empty. Keep text saves in guest memory
    // so a branch sees its own writes, including temp-file renames. Leave
    // the game's asset reads and paths outside the profile alone.
    static string profile;
    static readonly Dictionary<string, string> saves = new Dictionary<string, string>();
    static bool InProfile(string path) {
        return profile != null && path != null && path.StartsWith(profile, StringComparison.Ordinal) && !path.Contains("/../");
    }
    public static bool FileExists(string path) { return InProfile(path) ? saves.ContainsKey(path) : File.Exists(path); }
    public static string ReadText(string path) {
        if (!InProfile(path)) return File.ReadAllText(path);
        if (!saves.TryGetValue(path, out var text)) throw new FileNotFoundException(path);
        return text;
    }
    public static void WriteText(string path, string text) {
        if (InProfile(path)) saves[path] = text ?? "";
        else File.WriteAllText(path, text);
    }
    public static DirectoryInfo CreateDir(string path) {
        return profile != null && (path + "/" == profile || InProfile(path)) ? null : Directory.CreateDirectory(path);
    }
    public static void MoveFile(string source, string destination) {
        if (!InProfile(source) || !InProfile(destination)) { File.Move(source, destination); return; }
        if (saves.ContainsKey(destination)) throw new IOException("Destination exists");
        saves[destination] = ReadText(source);
        saves.Remove(source);
    }
    public static void ReplaceFile(string source, string destination, string backup) {
        if (!InProfile(source) || !InProfile(destination) || (backup != null && !InProfile(backup))) {
            File.Replace(source, destination, backup);
            return;
        }
        var text = ReadText(source);
        var previous = ReadText(destination);
        if (backup != null) saves[backup] = previous;
        saves[destination] = text;
        saves.Remove(source);
    }
    // Run once after startup in a disposable player. Don't rely on a
    // particular menu layout or a game's own command-line parser.
    public static void Load() {
        profile = Application.persistentDataPath + "/";
        // Diagnostic messages are not part of the simulation. Preserve
        // argument evaluation and surface actual warnings and exceptions.
        Debug.unityLogger.filterLogType = LogType.Warning;
        int level = int.Parse(Environment.GetEnvironmentVariable("CUT_LEVEL"));
        // Other components can spawn random bodies in Start before the
        // movement component runs. Seed every reload before those callbacks.
        int seed = int.Parse(Environment.GetEnvironmentVariable("CUT_SEED"));
        SceneManager.sceneLoaded += (scene, mode) => UnityEngine.Random.InitState(seed);
        UnityEngine.Random.InitState(seed);
        if (level != 0) SceneManager.LoadScene(level);
        if (Environment.GetEnvironmentVariable("CUT_SCOUT") != null) {
            var timer = new GameObject();
            UnityEngine.Object.DontDestroyOnLoad(timer);
            timer.AddComponent<Deadline>();
        }
    }
    class Deadline : MonoBehaviour {
        int age;
        void Update() {
            if (++age > 600 && frame == 0) Application.Quit(1);
        }
    }
    public static void Enter(Action callback) { enter = callback; enter(); }
    public static float Horizontal(Component component) { polled |= 1; return h; }
    public static float Vertical(Component component) { polled |= 2; return v; }
    public static Vector2 Movement(object source) { polled |= 3; return new Vector2(h, v); }
    public static bool Button(object source) { polled |= 4; return button; }
    public static bool Negative(Component component) { polled |= 1; return h < 0; }
    public static bool Positive(Component component) { polled |= 2; return h > 0; }
    public static bool Pulse() { return frame == Time.captureFramerate; }
    public static bool Launch(Component component) { return Pulse(); }
    public static bool Rendering() { return SystemInfo.graphicsDeviceType != UnityEngine.Rendering.GraphicsDeviceType.Null; }
    public static void Watch(Component component) { reader = component; }
    public static void DestroyObject(UnityEngine.Object target) {
#if VECTOR
        // Leave the last pose intact for LateUpdate (e.g. a camera still
        // following this object). There will be no next tick in this cut.
        if (capturing && reader && (target == reader || target == reader.gameObject)) {
            boundary = true;
            return;
        }
#endif
        UnityEngine.Object.Destroy(target);
    }
    public static void LoadLevel(int index) {
#if VECTOR
        // A clip owns one scene. Stop on the request, before Unity starts
        // loading the next scene's files. Startup and scouting still load it.
        if (capturing) { boundary = true; return; }
#endif
        SceneManager.LoadScene(index);
    }

    // Measure when gameplay actually consumes the pair. No managed object
    // names, transforms or callbacks from the scout go into the cut.
    class Scout : MonoBehaviour {
        int first, last, reads;
        readonly string trial = Environment.GetEnvironmentVariable("CUT_SCOUT");
        Rigidbody[] bodies;
        readonly List<string> samples = new List<string>();

        void LateUpdate() {
            ++frame;
            if ((polled & 3) == 3 && (bodies == null || frame == last + 1)) {
                if (first == 0 || frame != last + 1) first = frame;
                last = frame;
            }
            reads |= polled;
            polled = 0;
            int hz = Time.captureFramerate;
            if (first != 0 && frame == last && frame == first + hz / 5) {
                bodies = UnityEngine.Object.FindObjectsOfType<Rigidbody>();
                h = trial.EndsWith("right") ? 1 : trial.EndsWith("left") ? -1 : 0;
                v = trial.StartsWith("forward") ? 1 : trial == "back" ? -1 : 0;
                button = trial == "button";
            }
            // Contacts after the end of steering can vary across launches.
            // Compare only the uninterrupted interval that consumed input.
            if (bodies != null && frame == last) {
                for (int i = 0; i < bodies.Length; ++i) {
                    if (!bodies[i]) continue;
                    var p = bodies[i].position;
                    samples.Add(string.Format(System.Globalization.CultureInfo.InvariantCulture,
                        "{0} {1} {2:R} {3:R} {4:R}", frame, i, p.x, p.y, p.z));
                }
            }
            if (first != 0 && (frame - last >= hz || frame - first >= hz * 4)) {
                File.WriteAllLines("motion", samples.ToArray());
                File.WriteAllText("polls", first + " " + last + " " + hz + " " + reads);
                Application.Quit();
            } else if (frame > hz * 12) Application.Quit(1);
        }
    }
#else
    public static float Horizontal(Component component) { reader = component; return h; }
    public static float Vertical(Component component) { reader = component; return v; }
    public static bool aKey(Component component) { return Horizontal(component) < 0; }
    public static bool dKey(Component component) { return Horizontal(component) > 0; }
    public static bool spaceKey(Component component) { actionReader = component; return frame == action; }
#endif

    public static void OneShot(AudioSource source, AudioClip clip) { ScaledShot(source, clip, 1); }

    public static void PointShot(AudioClip clip, Vector3 position, float scale) {
        ScaledShot(null, clip, scale);
    }

    public static void ScaledShot(AudioSource source, AudioClip clip, float scale) {
        if (clips == null) return;
        for (int i = 0; i < clips.Length; i++) {
            if (!ReferenceEquals(clips[i], clip)) continue;
            if (used == cues.Length) throw new InvalidOperationException("Audio buffer exhausted");
            cues[used++] = cueIds[i];
            cues[used++] = source ? source.pitch : 1;
            cues[used++] = source ? source.volume * scale : scale;
            return;
        }
        throw new InvalidOperationException("Unknown audio clip");
    }

    static void Track(Collider shape) {
        if (!shape || !shape.enabled || (!shape.attachedRigidbody && !shape.isTrigger)) return;
        if (count == shapes.Length) throw new InvalidOperationException("Collider buffer exhausted");
        shapes[count++] = shape;
    }

    public static void Spawn(GameObject obj) {
        if (shapes != null) Track(obj.GetComponent<Collider>());
    }

    public static unsafe void SetAxes(float* io) {
        h = io[0]; v = io[1];
#if VECTOR
        // Keep the two-float exchange shared with the desktop recorder.
        button = h > 1;
        if (button) h -= 4;
#endif
    }

#if VECTOR
    static Rigidbody[] actors;
    static bool capturing, boundary;

    static void Layout() {
        var rows = new List<string>();
        foreach (var shape in UnityEngine.Object.FindObjectsOfType<Collider>()) {
            if (!shape.enabled) continue;
            var body = shape.attachedRigidbody;
            var t = shape.transform;
            var box = shape as BoxCollider;
            var center = shape.bounds.center;
            var size = box ? Vector3.Scale(box.size, t.lossyScale) : shape.bounds.size;
            var rotation = box ? t.rotation : Quaternion.identity;
            if (body) {
                var inv = Quaternion.Inverse(body.rotation);
                center = inv * (center - body.position);
                rotation = inv * rotation;
            }
            rows.Add(JsonUtility.ToJson(new Shape {
                body = body ? Array.IndexOf(actors, body) : -1,
                trigger = shape.isTrigger, sphere = shape is SphereCollider,
                center = center, size = size, rotation = rotation
            }));
        }
        File.WriteAllText("layout.json", "[" + string.Join(",", rows) + "]");
    }

    [Serializable] class Shape {
        public int body;
        public bool trigger, sphere;
        public Vector3 center, size;
        public Quaternion rotation;
    }
#endif

#if !ROCKET
    static void Discover() {
#if VECTOR
        capturing = true;
        boundary = false;
        eye = Camera.main;
        actors = UnityEngine.Object.FindObjectsOfType<Rigidbody>();
        // A reload can assign different instance IDs to identical scenes.
        // Order the observation slots once, before any recorded input.
        Array.Sort(actors, (a, b) => {
            var p = a.position;
            var q = b.position;
            int x = p.x.CompareTo(q.x), z = p.z.CompareTo(q.z);
            return x != 0 ? x : z != 0 ? z : p.y.CompareTo(q.y);
        });
        int capacity = actors.Length;
#elif MEMORY_POSES
        const int capacity = 0;
#else
        eye = Camera.main;
        var controlled = reader.GetComponent<Collider>();
        RaycastHit hit;
        if (!controlled || !controlled.attachedRigidbody ||
            !Physics.Raycast(controlled.bounds.center, Vector3.down, out hit))
            throw new InvalidOperationException("Expected an input reader on a body above a collider");
        ground = hit.collider;
        // A compound body has one pose, even when it owns several colliders.
        var all = new List<Collider> { controlled };
        foreach (var shape in UnityEngine.Object.FindObjectsOfType<Collider>(true)) {
            if (!shape.enabled) continue;
            var body = shape.attachedRigidbody;
            if (body ? !all.Exists(s => s.attachedRigidbody == body) : shape.isTrigger) all.Add(shape);
        }
        int capacity = Math.Max(8, all.Count);
        shapes = new Collider[capacity];
        count = 0;
        foreach (var shape in all) Track(shape);
#endif
        clips = Resources.FindObjectsOfTypeAll<AudioClip>();
        // Reloading for a warmup can leave several copies of the same
        // generated sound alive. A later contact must emit the same cue
        // number in a recording and in a freshly warmed checkpoint.
        Array.Sort(clips, (a, b) => {
            int order = String.CompareOrdinal(a.name, b.name);
            return order != 0 ? order : a.length.CompareTo(b.length);
        });
        var lengths = new List<float>();
        cueIds = new int[clips.Length];
        for (int i = 0; i < clips.Length; i++) {
            if (i == 0 || clips[i].name != clips[i-1].name || clips[i].length != clips[i-1].length)
                lengths.Add(clips[i].length);
            cueIds[i] = lengths.Count;
        }
        durations = lengths.ToArray();
        CueOffset = 2 + capacity * Stride;
        Words = CueOffset + cues.Length + 11;
#if VECTOR
        // Keep the scene boundary immediately before the phase counters.
        if (eye) Words++;
#endif
        if (Words > 1024) throw new InvalidOperationException("Scene exceeds exchange page");
    }

#if !MEMORY_POSES
    static unsafe void Sample(Collider shape, float* p) {
        var body = shape.attachedRigidbody;
        var t = shape.transform;
        var pos = body ? body.position : t.position;
        var vel = body ? body.velocity : Vector3.zero;
        var q = body ? body.rotation : t.rotation;
        p[0] = pos.x; p[1] = pos.y; p[2] = pos.z;
        p[3] = vel.x; p[4] = vel.y; p[5] = vel.z;
        p[6] = q.x; p[7] = q.y; p[8] = q.z; p[9] = q.w;
        p[10] = shape is SphereCollider ? ((SphereCollider)shape).radius * t.lossyScale.x : 0;
        p[11] = shape.isTrigger ? t.lossyScale.x : 0;
    }
#endif

    public static unsafe void Observe(float* io) {
#if VECTOR
        io[Words-5] = boundary || !reader ? -1 : 0;
        for (int i = 0; i < actors.Length; ++i) {
            var body = actors[i];
            float* p = io + 2 + i * Stride;
            for (int j = 0; j < Stride; ++j) p[j] = 0;
            if (!body || !body.gameObject.activeInHierarchy) continue;
            var pos = body.position;
            var rot = body.rotation;
            p[0] = pos.x; p[1] = pos.y; p[2] = pos.z;
            p[6] = rot.x; p[7] = rot.y; p[8] = rot.z; p[9] = rot.w;
        }
#elif !MEMORY_POSES
        for (int i = 2; i < CueOffset; i++) io[i] = 0;
        for (int i = 0; i < count; i++) {
            var shape = shapes[i];
            if (shape && shape.enabled && shape.gameObject.activeInHierarchy) Sample(shape, io + 2 + i * Stride);
        }
#endif
#if VECTOR || !MEMORY_POSES
        if (eye) {
            var camera = io + CueOffset + cues.Length;
            var pos = eye.transform.position;
            var q = eye.transform.rotation;
            camera[0] = pos.x; camera[1] = pos.y; camera[2] = pos.z;
            camera[3] = q.x; camera[4] = q.y; camera[5] = q.z; camera[6] = q.w;
        }
#endif
        for (int i = 0; i < cues.Length; i++) io[CueOffset + i] = i < used ? cues[i] : 0;
        used = 0;
        var phases = io + Words - 4;
        phases[0] = Time.frameCount - origin;
        phases[1] = fixedSteps; phases[2] = updates; phases[3] = lateSteps;
    }
#endif

    // Prune leaves only. Keep Unity's ordering, repeated phases and the
    // native loopConditionFunction on the FixedUpdate group.
    static bool Keep(ref PlayerLoopSystem system, ref IntPtr first) {
        if (system.subSystemList == null) {
            var name = system.type?.Name ?? "";
            if (name == "WaitForLastPresentationAndUpdateTime") {
                first = system.updateFunction;
                return true;
            }
            return name.StartsWith("ScriptRun") ||
                (name.StartsWith("Physics") && !name.StartsWith("Physics2D") && !name.Contains("Cloth"));
        }
        var children = new List<PlayerLoopSystem>();
        foreach (var child in system.subSystemList) {
            var copy = child;
            if (Keep(ref copy, ref first)) children.Add(copy);
        }
        system.subSystemList = children.ToArray();
        return children.Count != 0;
    }

    static void ReadKeys(string keys, int index) {
        if (keys == null || index < 0 || index >= keys.Length) return;
        int k = keys[index] - '0';
        h = (k & 1) - ((k >> 1) & 1);
        v = ((k >> 2) & 1) - ((k >> 3) & 1);
#if VECTOR
        button = (k & 16) != 0;
#endif
    }

    class Cut : MonoBehaviour {
        readonly int StartFrame = int.Parse(Environment.GetEnvironmentVariable("CUT_FRAME") ?? "186");
        IntPtr timeSlot;
        string route = Environment.GetEnvironmentVariable("CUT_INPUT");
        string lightingDir = Environment.GetEnvironmentVariable("CUT_LIGHTING");
        string[] warmups = Environment.GetEnvironmentVariable("CUT_WARMUP")?.Split(',') ?? new string[0];
        BinaryWriter writer;

        void FixedUpdate() { ++fixedSteps; }

        void NextInput() {
            var keys = writer != null ? route : pass < warmups.Length ? warmups[pass] : null;
            ReadKeys(keys, frame + 1 - StartFrame);
        }

        void Update() { ++updates; }

        unsafe void LateUpdate() {
            ++frame; ++lateSteps;
            if (frame < StartFrame - 6) return;
            if (frame == StartFrame - 6) {
                Discover();
                if (route == null && pass == warmups.Length) {
                    var loop = PlayerLoop.GetCurrentPlayerLoop();
                    Keep(ref loop, ref timeSlot);
                    if (timeSlot == IntPtr.Zero) throw new InvalidOperationException("Missing Unity time phase");
                    PlayerLoop.SetPlayerLoop(loop);
                }
            }
            var io = stackalloc float[Words];
            // Compile the delayed spawn, pickup trigger and sample paths
            // before freezing Mono. Reference players run the default loop.
            if (pass < warmups.Length) {
                NextInput();
                if (frame >= StartFrame) Observe(io);
                if (frame == StartFrame + warmups[pass].Length - 1) {
                    h = v = 0;
#if VECTOR
                    button = false;
                    capturing = false;
                    // This player has its own empty HOME. A warmup can set
                    // a high score, changing the next run's control flow.
                    PlayerPrefs.DeleteAll();
                    saves.Clear();
#endif
                    pass++;
#if DISCOVER
                    if (enter != null) enter();
#else
                    var restart = Environment.GetEnvironmentVariable("CUT_RESTART");
                    if (restart != null) actionReader.SendMessage(restart);
#endif
                    else SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
                }
                return;
            }
            if (frame == StartFrame - 1) {
                origin = Time.frameCount;
                fixedSteps = updates = lateSteps = 0;
                used = 0;
                if (route != null) {
                    if (lightingDir != null) Measure(lightingDir);
                    writer = new BinaryWriter(File.Create("reference.bin"));
                    NextInput();
                    return;
                }
                // A stripped cut leaves the camera area of the exchange
                // unused. Never serialize uninitialized stack words.
                for (int i = 0; i < Words; ++i) io[i] = 0;
                SetAxes(io);
                Observe(io);
#if VECTOR
                Layout();
                // End-of-round score formatting can be the first padded
                // number in the scene. Compile the growable buffer path
                // before Mono's executable pages are frozen.
                var buffer = new System.Text.StringBuilder(8);
                buffer.Append(' ', 32);
                buffer.Insert(0, "0");
                // A collection walks every thread, including ones outside
                // the slice. Reclaim the warmup first, then defer collection
                // for the bounded run in both the CPU player and its clones.
                GC.Collect();
                UnityEngine.Scripting.GarbageCollector.GCMode = UnityEngine.Scripting.GarbageCollector.Mode.Disabled;
#endif
                var stage = new Stage();
                for (int i = 0; i < Words; i++) stage.frame[i] = io[i];
                File.WriteAllText("stage.json", JsonUtility.ToJson(stage));
                arm(timeSlot, typeof(Probe).GetMethod("SetAxes").MethodHandle.GetFunctionPointer(),
                    typeof(Probe).GetMethod("Observe").MethodHandle.GetFunctionPointer());
            } else if (writer != null) {
                if (lightingDir != null) Measure(lightingDir);
                Observe(io);
                for (int i = 2; i < Words; i++) writer.Write(io[i]);
                NextInput();
                if (io[3] < -.1f || frame == StartFrame + route.Length - 1) {
                    writer.Close();
                    writer = null;
                    Application.Quit();
                }
            }
        }
    }
}
