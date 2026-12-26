// Sample the live player's material response, not a screen-space replay.
// This first path handles flat, untextured meshes under a directional light.
using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using Object = UnityEngine.Object;

static class Visuals {
    [Serializable] class Geometry {
        public Vector3[] vertices;
        public int[] triangles, faces;
    }
    [Serializable] class Surface {
        public string name, atlas;
        public int mesh;
        public float gain;
    }
    [Serializable] class World {
        public int camera;
        public float near, far, density, shadowDistance, shadowStrength;
        public Color background, fog;
        public Vector3 light;
    }
    static readonly List<Mesh> meshes = new List<Mesh>();
    static readonly List<Material> materials = new List<Material>();
    static readonly List<Geometry> geometry = new List<Geometry>();
    static readonly List<Surface> surfaces = new List<Surface>();
    static readonly World world = new World();
    static readonly Vector3[] directions = { Vector3.right, Vector3.left, Vector3.up,
        Vector3.down, Vector3.forward, Vector3.back };

    public static int SurfaceId(GameObject go, bool gpu) {
        var renderer = go.GetComponent<MeshRenderer>();
        if (!renderer || !renderer.enabled) return -1;
        var mesh = go.GetComponent<MeshFilter>().sharedMesh;
        var material = renderer.sharedMaterial;
        if (mesh.subMeshCount != 1 || (!gpu && (!mesh.isReadable || material.mainTexture || material.shader.name != "Standard")))
            throw new NotSupportedException("Expected a readable, untextured Standard mesh: " + go.name);
        if (!meshes.Contains(mesh)) {
            meshes.Add(mesh);
            // GPU capture needs only the mesh/material identity. The draw
            // supplies the geometry even if the CPU copy has been discarded.
            if (!gpu) {
                var faces = Array.ConvertAll(mesh.normals, n => Array.FindIndex(directions, d => d == n));
                if (faces.Length != mesh.vertexCount || Array.IndexOf(faces, -1) >= 0)
                    throw new NotSupportedException("Expected axis-aligned normals: " + mesh.name);
                geometry.Add(new Geometry { vertices = mesh.vertices, triangles = mesh.triangles, faces = faces });
            }
        }
        int index = meshes.IndexOf(mesh);
        for (int i = 0; i < materials.Count; i++)
            if (materials[i] == material && surfaces[i].mesh == index) return i;
        materials.Add(material);
        surfaces.Add(new Surface { name = material.name, mesh = index });
        return materials.Count - 1;
    }

    public static void Capture(string dir) {
        var camera = Object.FindObjectOfType<Camera>();
        var sun = Object.FindObjectOfType<Light>();
        if (QualitySettings.activeColorSpace != ColorSpace.Gamma || !sun.enabled ||
            sun.type != LightType.Directional || camera.clearFlags != CameraClearFlags.Color ||
            (RenderSettings.fog && RenderSettings.fogMode != FogMode.Exponential))
            throw new NotSupportedException("Expected gamma space, directional light, solid background and exponential fog");
        world.camera = camera.gameObject.GetInstanceID();
        world.near = camera.nearClipPlane; world.far = camera.farClipPlane;
        world.background = camera.backgroundColor;
        world.fog = RenderSettings.fogColor;
        world.density = RenderSettings.fog ? RenderSettings.fogDensity : 0;
        world.light = sun.transform.forward;
        world.shadowDistance = QualitySettings.shadowDistance;
        world.shadowStrength = sun.shadows == LightShadows.None ? 0 : sun.shadowStrength;

        // A perspective test plane gives one sample per view direction. Each
        // row changes only the shading normal. The two columns separate the
        // indirect response from the fully lit one for dynamic WebGL shadows.
        const int size = 96;
        var plane = new GameObject("Material probe");
        var eye = new GameObject("Probe camera").AddComponent<Camera>();
        eye.enabled = false;
        eye.transform.position = camera.transform.position;
        plane.transform.position = eye.transform.position + Vector3.forward;
        plane.layer = 30; eye.cullingMask = 1 << plane.layer;
        eye.fieldOfView = camera.fieldOfView;
        eye.aspect = 1.5f / Mathf.Tan(eye.fieldOfView * Mathf.Deg2Rad / 2);
        eye.clearFlags = CameraClearFlags.Color;
        var mesh = new Mesh();
        mesh.vertices = new[] { new Vector3(-2,-2), new Vector3(-2,2), new Vector3(2,2), new Vector3(2,-2) };
        mesh.triangles = new[] { 0, 1, 2, 0, 2, 3 };
        plane.AddComponent<MeshFilter>().sharedMesh = mesh;
        var renderer = plane.AddComponent<MeshRenderer>();
        renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        // Highlights can exceed 1 before fog. Keep that range through
        // readback and store one scale factor per material alongside the PNG.
        var target = RenderTexture.GetTemporary(size, size, 24, RenderTextureFormat.ARGBHalf);
        var hdr = new Texture2D(size*2, size*directions.Length, TextureFormat.RGBAHalf, false);
        var atlas = new Texture2D(size*2, size*directions.Length, TextureFormat.RGB24, false);
        var old = RenderTexture.active;
        bool fog = RenderSettings.fog;
        try {
            RenderSettings.fog = false;
            eye.targetTexture = target;
            for (int i = 0; i < materials.Count; i++) {
                renderer.sharedMaterial = materials[i];
                for (int lit = 0; lit <= 1; lit++) {
                    sun.enabled = lit == 1;
                    for (int face = 0; face < directions.Length; face++) {
                        var n = directions[face];
                        mesh.normals = new[] { n,n,n,n };
                        eye.Render();
                        RenderTexture.active = target;
                        hdr.ReadPixels(new Rect(0,0,size,size), lit*size, face*size, false);
                    }
                }
                var pixels = hdr.GetPixels();
                float gain = 1;
                foreach (var pixel in pixels) gain = Mathf.Max(gain, pixel.maxColorComponent);
                for (int j = 0; j < pixels.Length; j++) pixels[j] /= gain;
                surfaces[i].gain = gain;
                atlas.SetPixels(pixels);
                surfaces[i].atlas = Convert.ToBase64String(atlas.EncodeToPNG());
            }
            // Unity 2018's JsonUtility skips nested lists from a probe DLL.
            var lines = new List<string> { JsonUtility.ToJson(world) };
            foreach (var g in geometry) lines.Add(JsonUtility.ToJson(g));
            foreach (var s in surfaces) lines.Add(JsonUtility.ToJson(s));
            File.WriteAllLines(Path.Combine(dir, "graphics.jsonl"), lines.ToArray());
        } finally {
            sun.enabled = true; RenderSettings.fog = fog;
            RenderTexture.active = old; eye.targetTexture = null;
            RenderTexture.ReleaseTemporary(target);
            plane.SetActive(false);
            Object.Destroy(eye.gameObject); Object.Destroy(plane); Object.Destroy(mesh);
            Object.Destroy(hdr); Object.Destroy(atlas);
        }
    }

    // Validation only. These images are never included in a cut.
    public static void Reference(string dir, int tick) {
        var camera = Object.FindObjectOfType<Camera>();
        var target = RenderTexture.GetTemporary(640, 400, 24);
        var old = RenderTexture.active;
        var image = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
        camera.targetTexture = target;
        camera.Render();
        camera.targetTexture = null;
        RenderTexture.active = target;
        image.ReadPixels(new Rect(0,0,target.width,target.height), 0, 0);
        File.WriteAllBytes(Path.Combine(dir, "camera-" + tick + ".png"), image.EncodeToPNG());
        RenderTexture.active = old;
        RenderTexture.ReleaseTemporary(target); Object.Destroy(image);
    }
}
