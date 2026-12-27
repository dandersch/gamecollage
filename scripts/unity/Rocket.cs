using System;
using UnityEngine;
using RocketSlam.Gameplay;
using RocketSlam.Rocket;

public static partial class Probe {
    static LandingSession session;
    static EasyAssist assist;

    // Fly the upper descent on the desktop. Hand the throttle to the
    // caller at the same boundary as NextInput and SetAxes.
    static readonly int handoff = int.Parse(Environment.GetEnvironmentVariable("CUT_FRAME")) - 1;
    public static bool Pressed_thrust(object action) { return frame < handoff ? frame >= 399 : v > 0; }

    static void Flight() {
        // Disabling presentation and score tracking also unregisters their
        // event handlers, so impacts never start a mixer or write saves.
        foreach (var script in UnityEngine.Object.FindObjectsByType<MonoBehaviour>()) {
            if (script is LandingSession s) session = s;
            if (script is EasyAssist a) assist = a;
            if (!(script is LandingSession || script is EasyAssist || script is PlayerControls ||
                  script is RocketController || script is LevelRuntime)) script.enabled = false;
        }
    }

    static void Discover() {
        Words = 26;
        if (!session || !assist || !Mathf.Approximately(Time.fixedDeltaTime, .02f))
            throw new InvalidOperationException("Expected an assisted 50 Hz landing");
    }

    [Serializable] class Stage {
        public Vector3 target = session.TargetPosition;
        public float speedLimit = session.Evaluator.Criteria.maxVerticalSpeed;
        public float[] frame = new float[Words];
    }

    public static unsafe void Observe(float* io) {
        var r = session.Rocket;
        var e = session.Evaluator;
        var p = r.Position;
        var speed = r.Velocity;
        var q = r.Rotation;
        io[2] = p.x; io[3] = p.y; io[4] = p.z;
        io[5] = speed.x; io[6] = speed.y; io[7] = speed.z;
        io[8] = q.x; io[9] = q.y; io[10] = q.z; io[11] = q.w;
        io[12] = r.RadarAltitude; io[13] = r.FuelKg / r.StartFuelKg;
        io[14] = r.CurrentThrust; io[15] = r.LegDeployProgress;
        io[16] = (int)assist.Cue.kind; io[17] = assist.Cue.distance;
        io[18] = (int)e.State; io[19] = (int)e.Reason;
        io[20] = e.SettleTimer; io[21] = e.TouchdownVerticalSpeed;
        io[22] = Time.frameCount - origin;
        io[23] = fixedSteps; io[24] = updates; io[25] = lateSteps;
    }
}
