// Headless entry point for a short cut of Don't Fall's first wave.
using System;
using System.IO;
using System.Runtime.InteropServices;
using UnityEngine;

public static partial class Probe {
    [DllImport("checkpoint")] static extern void checkpoint(IntPtr pc);
    static Action steer, chase;
    static Rigidbody player, enemy;
    static Transform focus;
    static float h, v;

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

    static Action UpdateOf(Component script) {
        return (Action)Delegate.CreateDelegate(typeof(Action), script, "Update");
    }

    static unsafe void Sample(Rigidbody body, float* p) {
        var pos = body.position;
        var vel = body.velocity;
        var q = body.rotation;
        p[0] = pos.x; p[1] = pos.y; p[2] = pos.z;
        p[3] = vel.x; p[4] = vel.y; p[5] = vel.z;
        p[6] = q.x; p[7] = q.y; p[8] = q.z; p[9] = q.w;
    }

    static unsafe void Observe(float* io) {
        Sample(player, io + 2);
        Sample(enemy, io + 12);
        var dir = focus.forward;
        io[22] = dir.x; io[23] = dir.z;
    }

    public static unsafe void Step(float* io) {
        h = io[0]; v = io[1];
        steer();
        chase();
        Physics.Simulate(Time.fixedDeltaTime);
        Observe(io);
    }

    class Cut : MonoBehaviour {
        const int StartFrame = 186;
        int frame;
        string route = Environment.GetEnvironmentVariable("CUT_INPUT");
        BinaryWriter writer;

        // On reference runs Unity owns the frame loop. Set the next input
        // after the previous physics step and before the game's Update.
        void FixedUpdate() {
            if (writer == null) return;
            int index = frame + 1 - StartFrame;
            if (index < 0 || index >= route.Length) return;
            int k = route[index] - '0';
            h = (k & 1) - ((k >> 1) & 1);
            v = ((k >> 2) & 1) - ((k >> 3) & 1);
        }

        unsafe void LateUpdate() {
            ++frame;
            var io = stackalloc float[24];
            if (writer != null && frame > StartFrame) {
                Observe(io);
                for (int i = 2; i < 22; i++) writer.Write(io[i]);
                if (frame == StartFrame + route.Length) {
                    writer.Close();
                    writer = null;
                    Application.Quit();
                }
                return;
            }
            // Let Mono warm the collision callback on the first hit.
            if (frame != StartFrame - 3) return;
            var input = GameObject.Find("Player").GetComponent("InputHandler");
            var ai = GameObject.FindGameObjectWithTag("Enemy").GetComponent("EnemyController");
            player = input.GetComponent<Rigidbody>();
            enemy = ai.GetComponent<Rigidbody>();
            focus = GameObject.Find("Focal Point").transform;
            if (route != null) {
                writer = new BinaryWriter(File.Create("reference.bin"));
                return;
            }
            Physics.simulationMode = SimulationMode.Script;
            steer = UpdateOf(input);
            chase = UpdateOf(ai);
            // The last normal Update has already queued both forces.
            Physics.Simulate(Time.fixedDeltaTime);
            io[0] = io[1] = 0;
            for (int i = 0; i < 2; i++) Step(io);
            File.WriteAllLines("stage.jsonl", new[] { JsonUtility.ToJson(new Stage()),
                JsonUtility.ToJson(new Ball(player)), JsonUtility.ToJson(new Ball(enemy)) });
            checkpoint(typeof(Probe).GetMethod("Step").MethodHandle.GetFunctionPointer());
            Application.Quit();
        }
    }
}
