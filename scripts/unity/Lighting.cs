// Run only in the separate graphical player. Integrate each live material
// over UVs to get its response to a grid of world-space normals. No texture
// coordinates, source images, Unity meshes or camera frames enter the cut.
using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

public static partial class Probe {
    [Serializable] class Lighting {
        public Vector3 light;
        public Color sky, horizon, deck;
        public float depth;
        public float[] profile = new float[9];
    }
    [Serializable] class Surface {
        public int slot;
        public float radius, trigger;
        public string response;
    }
    const int Columns = 32, Rows = 17, Samples = 12;
    static List<string> surfaces;
    static int sampled;

    static string Response(Material material) {
        // Each tile is an independent patch covering the whole UV square.
        var plane = new GameObject("Swatches");
        plane.layer = 30;
        var renderer = plane.AddComponent<MeshRenderer>();
        renderer.sharedMaterial = material;
        renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        var mesh = new Mesh();
        var vertices = new Vector3[Columns*Rows*4];
        var normals = new Vector3[vertices.Length];
        var coords = new Vector2[vertices.Length];
        var faces = new int[Columns*Rows*6];
        for (int j = 0; j < Rows; j++) for (int i = 0; i < Columns; i++) {
            int tile = j*Columns+i, start = tile*4;
            float a = i*2*Mathf.PI/Columns, b = (j/(Rows-1f)-.5f)*Mathf.PI;
            var normal = new Vector3(Mathf.Cos(a)*Mathf.Cos(b), Mathf.Sin(b), Mathf.Sin(a)*Mathf.Cos(b));
            for (int k = 0; k < 4; k++) {
                int x = k/2, y = (k ^ x) & 1;
                vertices[start+k] = new Vector3(i+x-Columns*.5f, j+y-Rows*.5f, 0);
                normals[start+k] = normal;
                coords[start+k] = new Vector2(x,y);
            }
            int f = tile*6;
            faces[f] = faces[f+3] = start;
            faces[f+1] = start+1; faces[f+2] = faces[f+4] = start+2; faces[f+5] = start+3;
        }
        mesh.vertices = vertices; mesh.triangles = faces; mesh.normals = normals; mesh.uv = coords;
        plane.AddComponent<MeshFilter>().sharedMesh = mesh;
        var cam = new GameObject("Swatch camera").AddComponent<Camera>();
        cam.enabled = false; cam.orthographic = true; cam.orthographicSize = Rows*.5f;
        cam.transform.position = Vector3.back * 50;
        cam.cullingMask = 1 << plane.layer;
        cam.clearFlags = CameraClearFlags.Color; cam.backgroundColor = Color.black;
        var target = RenderTexture.GetTemporary(Columns*Samples, Rows*Samples, 24);
        var image = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
        var old = RenderTexture.active;
        cam.targetTexture = target;
        cam.Render();
        RenderTexture.active = target;
        image.ReadPixels(new Rect(0,0,target.width,target.height),0,0,false);
        var pixels = image.GetPixels();
        var atlas = new Texture2D(Columns, Rows, TextureFormat.RGB24, false);
        for (int j = 0; j < Rows; j++) for (int i = 0; i < Columns; i++) {
            var sum = Color.clear;
            for (int y = 0; y < Samples; y++) for (int x = 0; x < Samples; x++)
                sum += pixels[(j*Samples+y)*target.width+i*Samples+x];
            atlas.SetPixel(i,j,sum/(Samples*Samples));
        }
        var result = Convert.ToBase64String(atlas.EncodeToPNG());
        RenderTexture.active = old;
        cam.targetTexture = null;
        RenderTexture.ReleaseTemporary(target);
        plane.SetActive(false);
        foreach (var obj in new UnityEngine.Object[] {cam.gameObject,plane,mesh,image,atlas}) UnityEngine.Object.Destroy(obj);
        return result;
    }

    static void Measure(string dir) {
        if (surfaces == null) {
            var lighting = new Lighting();
            foreach (var light in UnityEngine.Object.FindObjectsOfType<Light>())
                if (light.type == LightType.Directional) lighting.light = light.transform.forward;
            // Measure the distant environment above and below the horizon.
            var old = RenderTexture.active;
            var target = RenderTexture.GetTemporary(64,64,24);
            var image = new Texture2D(64,64,TextureFormat.RGB24,false);
            var cam = new GameObject("Sky meter").AddComponent<Camera>();
            cam.enabled = false; cam.fieldOfView = 90; cam.nearClipPlane = 40;
            cam.targetTexture = target;
            for (int i = 0; i < 4; i++) {
                cam.transform.rotation = Quaternion.Euler(0,90*i,0);
                cam.Render(); RenderTexture.active = target;
                image.ReadPixels(new Rect(0,0,64,64),0,0,false);
                foreach (var color in image.GetPixels(0,0,64,16)) lighting.horizon += color/4096;
                foreach (var color in image.GetPixels(0,32,64,16)) lighting.sky += color/4096;
            }
            // A palette-mapped surface doesn't use the full UV square.
            // Meter the actual support plane in isolation from directly above.
            var floor = ground.GetComponentInChildren<MeshRenderer>().gameObject;
            var layer = floor.layer;
            floor.layer = 30; cam.cullingMask = 1 << 30;
            lighting.depth = ground.bounds.size.y;
            // A coarse radial average preserves the taper without exporting
            // any of the platform's side faces or their surface detail.
            var bounds = ground.bounds;
            float reach = bounds.size.magnitude;
            for (int j = 0; j < lighting.profile.Length; j++) {
                var center = bounds.center;
                center.y = Mathf.Lerp(bounds.max.y-.01f, bounds.min.y+.01f, j/(lighting.profile.Length-1f));
                for (int k = 0; k < 12; k++) {
                    var direction = Quaternion.Euler(0, 30*k, 0) * Vector3.right;
                    RaycastHit hit;
                    if (ground.Raycast(new Ray(center + direction*reach, -direction), out hit, reach))
                        lighting.profile[j] += (reach-hit.distance)/12;
                }
            }
            cam.nearClipPlane = .1f; cam.orthographic = true;
            cam.orthographicSize = ground.bounds.extents.x*.4f;
            cam.transform.position = ground.bounds.center + Vector3.up*(lighting.depth+1);
            cam.transform.rotation = Quaternion.Euler(90,0,0);
            cam.Render(); RenderTexture.active = target;
            image.ReadPixels(new Rect(0,0,64,64),0,0,false);
            foreach (var color in image.GetPixels()) lighting.deck += color/4096;
            floor.layer = layer;
            RenderTexture.active = old; cam.targetTexture = null;
            RenderTexture.ReleaseTemporary(target);
            UnityEngine.Object.Destroy(cam.gameObject); UnityEngine.Object.Destroy(image);
            surfaces = new List<string> { JsonUtility.ToJson(lighting) };
        }
        if (sampled == count) return;
        for (; sampled < count; sampled++) {
            var shape = shapes[sampled];
            var renderer = shape.GetComponentInChildren<MeshRenderer>(true);
            if (!renderer) throw new InvalidOperationException("Missing surface for " + shape);
            var sphere = shape as SphereCollider;
            float scale = shape.transform.lossyScale.x;
            surfaces.Add(JsonUtility.ToJson(new Surface { slot=sampled, radius=sphere ? sphere.radius*scale : 0,
                trigger=shape.isTrigger ? scale : 0, response=Response(renderer.sharedMaterial) }));
        }
        File.WriteAllLines(Path.Combine(dir,"lighting.jsonl"), surfaces);
    }
}
