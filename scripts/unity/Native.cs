// Headless entry point for a short cut of Don't Fall's first wave.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using UnityEngine;
using UnityEngine.LowLevel;
using UnityEngine.SceneManagement;

public static partial class Probe {
    [DllImport("checkpoint")] static extern void arm(IntPtr slot, IntPtr input, IntPtr observe);
    static Rigidbody player, enemy, projectile;
    static Transform focus;
    static float h, v;
    static int origin, fixedSteps, updates, lateSteps;
    static bool warmed;
    const int Words = 43;

    [Serializable] class Ball {
        public Vector3 position, scale;
        public Quaternion rotation;
        public float radius;
        public Ball(Rigidbody body) {
            position = body.position;
            rotation = body.rotation;
            scale = body.transform.lossyScale;
            radius = body.GetComponent<SphereCollider>().radius;
        }
    }
    [Serializable] class Stage {
        public float fov = Camera.main.fieldOfView;
        public Vector3[] rim = Support(GameObject.Find("Island").GetComponent<MeshCollider>());
    }

    public static void Begin() {
        Time.captureFramerate = Mathf.RoundToInt(1 / Time.fixedDeltaTime);
        UnityEngine.Random.InitState(41);
        new GameObject().AddComponent<Cut>();
    }

    public static float GetAxis(string axis) { return axis[0] == 'H' ? h : v; }

    public static unsafe void SetAxes(float* io) {
        h = io[0]; v = io[1];
    }

    static unsafe void Sample(Rigidbody body, float* p) {
        var pos = body.position;
        var vel = body.velocity;
        var q = body.rotation;
        p[0] = pos.x; p[1] = pos.y; p[2] = pos.z;
        p[3] = vel.x; p[4] = vel.y; p[5] = vel.z;
        p[6] = q.x; p[7] = q.y; p[8] = q.z; p[9] = q.w;
    }

    public static unsafe void Observe(float* io) {
        Sample(player, io + 2);
        Sample(enemy, io + 12);
        var dir = focus.forward;
        io[22] = dir.x; io[23] = dir.z;
        io[24] = Time.frameCount - origin;
        io[25] = fixedSteps; io[26] = updates; io[27] = lateSteps;
        Sample(projectile, io + 28);
        var pickup = GameObject.FindGameObjectWithTag("PowerUp");
        io[38] = pickup == null ? 0 : 1;
        if (pickup == null) {
            io[39] = io[40] = io[41] = io[42] = 0;
        } else {
            var t = pickup.transform;
            var pos = t.position;
            io[39] = pos.x; io[40] = pos.y; io[41] = pos.z; io[42] = t.rotation.y;
        }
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
        string warmup = Environment.GetEnvironmentVariable("CUT_WARMUP");
        BinaryWriter writer;

        void FixedUpdate() {
            ++fixedSteps;
            var keys = writer != null ? route : warmed ? null : warmup;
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
                player = GameObject.Find("Player").GetComponent<Rigidbody>();
                foreach (var obj in GameObject.FindGameObjectsWithTag("Enemy")) {
                    if (obj.GetComponent("MoveForward")) projectile = obj.GetComponent<Rigidbody>();
                    else enemy = obj.GetComponent<Rigidbody>();
                }
                focus = GameObject.Find("Focal Point").transform;
                if (route == null && warmed) {
                    var loop = PlayerLoop.GetCurrentPlayerLoop();
                    Keep(ref loop, ref timeSlot);
                    if (timeSlot == IntPtr.Zero) throw new InvalidOperationException("Missing Unity time phase");
                    PlayerLoop.SetPlayerLoop(loop);
                }
            }
            // Compile the delayed spawn, pickup trigger and sample paths
            // before freezing Mono. Reference players run the default loop.
            if (route == null && !warmed) {
                if (frame >= StartFrame) Observe(io);
                if (frame == StartFrame + warmup.Length - 1) {
                    h = v = 0;
                    warmed = true;
                    SceneManager.LoadScene(1);
                }
                return;
            }
            if (frame == StartFrame - 1) {
                origin = Time.frameCount;
                fixedSteps = updates = lateSteps = 0;
                if (route != null) {
                    writer = new BinaryWriter(File.Create("reference.bin"));
                    return;
                }
                io[0] = io[1] = 0;
                SetAxes(io);
                Observe(io);
                File.WriteAllLines("stage.jsonl", new[] { JsonUtility.ToJson(new Stage()),
                    JsonUtility.ToJson(new Ball(player)), JsonUtility.ToJson(new Ball(enemy)),
                    JsonUtility.ToJson(new Ball(projectile)) });
                arm(timeSlot, typeof(Probe).GetMethod("SetAxes").MethodHandle.GetFunctionPointer(),
                    typeof(Probe).GetMethod("Observe").MethodHandle.GetFunctionPointer());
            } else if (writer != null) {
                Observe(io);
                for (int i = 2; i < Words; i++) writer.Write(io[i]);
                if (frame == StartFrame + route.Length - 1) {
                    writer.Close();
                    writer = null;
                    Application.Quit();
                }
            }
        }
    }
}
