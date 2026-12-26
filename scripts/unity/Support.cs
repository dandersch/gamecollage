using UnityEngine;

public static partial class Probe {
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
}
