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
    static Component reader;
    static Camera eye;
    static Collider ground;
    const int Capacity = 8, Stride = 12, CameraOffset = 2 + Capacity * Stride, Words = CameraOffset + 11;
    static Collider[] shapes;
    static int count;
    static float h, v;
    static int origin, fixedSteps, updates, lateSteps;
    static int pass;

    [Serializable] class Stage {
        public float fov = eye.fieldOfView;
        public float ortho = eye.orthographic ? eye.orthographicSize : 0;
        public Vector3[] rim = Support(ground);
        public float[] frame = new float[Words];
    }

    public static void Begin() {
        Time.captureFramerate = Mathf.RoundToInt(1 / Time.fixedDeltaTime);
        UnityEngine.Random.InitState(int.Parse(Environment.GetEnvironmentVariable("CUT_SEED")));
        shapes = null;
        reader = null;
        new GameObject().AddComponent<Cut>();
    }

    public static float Horizontal(Component component) { reader = component; return h; }
    public static float Vertical(Component component) { reader = component; return v; }

    static void Track(Collider shape) {
        if (!shape || (!shape.attachedRigidbody && !shape.isTrigger)) return;
        if (count == Capacity) throw new InvalidOperationException("Collider buffer exhausted");
        shapes[count++] = shape;
    }

    public static void Spawn(GameObject obj) {
        if (shapes != null) Track(obj.GetComponent<Collider>());
    }

    static void Discover() {
        eye = Camera.main;
        var controlled = reader.GetComponent<Collider>();
        RaycastHit hit;
        if (!controlled || !controlled.attachedRigidbody ||
            !Physics.Raycast(controlled.bounds.center, Vector3.down, out hit) || !(hit.collider is MeshCollider))
            throw new InvalidOperationException("Expected an axis reader on a body above a mesh");
        ground = hit.collider;
        shapes = new Collider[Capacity];
        count = 0;
        Track(controlled);
        foreach (var shape in UnityEngine.Object.FindObjectsOfType<Collider>(true))
            if (shape != controlled) Track(shape);
    }

    public static unsafe void SetAxes(float* io) {
        h = io[0]; v = io[1];
    }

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

    public static unsafe void Observe(float* io) {
        for (int i = 2; i < CameraOffset; i++) io[i] = 0;
        for (int i = 0; i < count; i++) {
            var shape = shapes[i];
            if (shape && shape.enabled && shape.gameObject.activeInHierarchy) Sample(shape, io + 2 + i * Stride);
        }
        var camera = io + CameraOffset;
        var pos = eye.transform.position;
        var q = eye.transform.rotation;
        camera[0] = pos.x; camera[1] = pos.y; camera[2] = pos.z;
        camera[3] = q.x; camera[4] = q.y; camera[5] = q.z; camera[6] = q.w;
        camera[7] = Time.frameCount - origin;
        camera[8] = fixedSteps; camera[9] = updates; camera[10] = lateSteps;
    }

    // Prune leaves only. Keep Unity's ordering, repeated phases and the
    // native loopConditionFunction on the FixedUpdate group.
    static bool Keep(ref PlayerLoopSystem system, ref IntPtr first) {
        if (system.subSystemList == null) {
            var name = system.type.Name;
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

    class Cut : MonoBehaviour {
        const int StartFrame = 186;
        int frame;
        IntPtr timeSlot;
        string route = Environment.GetEnvironmentVariable("CUT_INPUT");
        string lightingDir = Environment.GetEnvironmentVariable("CUT_LIGHTING");
        string[] warmups = Environment.GetEnvironmentVariable("CUT_WARMUP")?.Split(',') ?? new string[0];
        BinaryWriter writer;

        void FixedUpdate() {
            ++fixedSteps;
            var keys = writer != null ? route : pass < warmups.Length ? warmups[pass] : null;
            int index = frame + 1 - StartFrame;
            if (keys == null || index < 0 || index >= keys.Length) return;
            int k = keys[index] - '0';
            h = (k & 1) - ((k >> 1) & 1);
            v = ((k >> 2) & 1) - ((k >> 3) & 1);
        }

        void Update() { ++updates; }

        unsafe void LateUpdate() {
            ++frame; ++lateSteps;
            if (frame < StartFrame - 6) return;
            var io = stackalloc float[Words];
            if (frame == StartFrame - 6) {
                Discover();
                if (route == null && pass == warmups.Length) {
                    var loop = PlayerLoop.GetCurrentPlayerLoop();
                    Keep(ref loop, ref timeSlot);
                    if (timeSlot == IntPtr.Zero) throw new InvalidOperationException("Missing Unity time phase");
                    PlayerLoop.SetPlayerLoop(loop);
                }
            }
            // Compile the delayed spawn, pickup trigger and sample paths
            // before freezing Mono. Reference players run the default loop.
            if (pass < warmups.Length) {
                if (frame >= StartFrame) Observe(io);
                if (frame == StartFrame + warmups[pass].Length - 1) {
                    h = v = 0;
                    pass++;
                    SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
                }
                return;
            }
            if (frame == StartFrame - 1) {
                origin = Time.frameCount;
                fixedSteps = updates = lateSteps = 0;
                if (route != null) {
                    if (lightingDir != null) Measure(lightingDir);
                    writer = new BinaryWriter(File.Create("reference.bin"));
                    return;
                }
                io[0] = io[1] = 0;
                SetAxes(io);
                Observe(io);
                var stage = new Stage();
                for (int i = 0; i < Words; i++) stage.frame[i] = io[i];
                File.WriteAllText("stage.json", JsonUtility.ToJson(stage));
                arm(timeSlot, typeof(Probe).GetMethod("SetAxes").MethodHandle.GetFunctionPointer(),
                    typeof(Probe).GetMethod("Observe").MethodHandle.GetFunctionPointer());
            } else if (writer != null) {
                if (lightingDir != null) Measure(lightingDir);
                Observe(io);
                for (int i = 2; i < Words; i++) writer.Write(io[i]);
                if (io[3] < -.1f || frame == StartFrame + route.Length - 1) {
                    writer.Close();
                    writer = null;
                    Application.Quit();
                }
            }
        }
    }
}
