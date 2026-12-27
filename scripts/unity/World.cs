// Graphics-only pass over a running Unity player. Renderer identities are
// local to this process; only rigid-body poses cross into the CPU capture.
using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

public static partial class Probe {
    [Serializable] class Geometry {
        public string positions, normals, uv, indices;
        public int[] counts;
        public string primitive;
        public Vector3 center, size;
    }
    [Serializable] class Finish {
        public Color color;
        public int texture;
        public Vector2 repeat, offset;
        public bool unlit;
        public float metallic, smoothness;
    }
    [Serializable] class Instance {
        public int mesh, body;
        public int[] materials;
        public bool cast, receive;
        public float[] matrix, world;
    }
    [Serializable] class Lamp {
        public bool sun, shadows;
        public Vector3 position, direction;
        public Color color;
        public float intensity, range;
    }
    [Serializable] class Patch {
        public Vector3 center;
        public float size;
        public string heights, image;
    }
    [Serializable] class Follow {
        public Vector3 anchor, offset;
        public Quaternion rotation;
        [NonSerialized] public List<Change> changes = new List<Change>();
    }
    [Serializable] class Change {
        public int index;
        public float[] matrix;
    }
    [Serializable] class SceneData {
        [NonSerialized] public List<Geometry> meshes = new List<Geometry>();
        [NonSerialized] public List<Finish> materials = new List<Finish>();
        public List<string> textures = new List<string>();
        [NonSerialized] public List<Instance> instances = new List<Instance>();
        [NonSerialized] public List<Lamp> lights = new List<Lamp>();
        [NonSerialized] public List<Patch> terrain = new List<Patch>();
        [NonSerialized] public List<Follow> follow = new List<Follow>();
        public Vector3[] bodies;
#if VECTOR
        public Vector3[] opening;
        public Vector3 eye;
#endif
        public Color ambient, background, fog;
        public float near, far, fov, ortho, density;
        public string[] sky;

        // In a stripped player JsonUtility omits collections of injected
        // types. Serialize each record as a root instead.
        static string Records<T>(List<T> list) {
            return "[" + string.Join(",", list.ConvertAll(v => JsonUtility.ToJson(v))) + "]";
        }
        static string Fields(object record) {
            string json = JsonUtility.ToJson(record);
            return json.Substring(0, json.Length - 1);
        }
        public string Json() {
            return Fields(this) + ",\"meshes\":" + Records(meshes) +
                ",\"materials\":" + Records(materials) + ",\"instances\":" + Records(instances) +
                ",\"lights\":" + Records(lights) + ",\"terrain\":" + Records(terrain) +
                ",\"follow\":[" + string.Join(",", follow.ConvertAll(f => Fields(f) +
                    ",\"changes\":" + Records(f.changes) + "}")) + "]}";
        }
    }

    class World : MonoBehaviour {
        readonly int start = int.Parse(Environment.GetEnvironmentVariable("CUT_FRAME")) - 1;
        readonly int followTicks = int.Parse(Environment.GetEnvironmentVariable("CUT_WORLD"));
        readonly int lead = int.Parse(Environment.GetEnvironmentVariable("CUT_LEAD") ?? "0");
        readonly string tape = Environment.GetEnvironmentVariable("CUT_TAPE");
        readonly string samples = Environment.GetEnvironmentVariable("CUT_GPU");
        readonly bool measure = Environment.GetEnvironmentVariable("CUT_SUMMARY") != null;
        readonly SceneData scene = new SceneData();
        readonly Dictionary<Mesh, int> meshes = new Dictionary<Mesh, int>();
        readonly Dictionary<Material, int> materials = new Dictionary<Material, int>();
        readonly Dictionary<Texture, int> textures = new Dictionary<Texture, int>();
        readonly List<MeshRenderer> renderers = new List<MeshRenderer>();
#if VECTOR
        Dictionary<Rigidbody, Vector3> opening;
#endif
        Rigidbody[] bodies;

        static string Encode(Array values) {
            var bytes = new byte[Buffer.ByteLength(values)];
            Buffer.BlockCopy(values, 0, bytes, 0, bytes.Length);
            return Convert.ToBase64String(bytes);
        }

        // Imported models often discard the CPU copy. Read each GPU stream
        // once and decode just the components used by the browser material.
        static string Attribute(Mesh mesh, byte[][] streams, VertexAttribute attr, int width) {
            if (!mesh.HasVertexAttribute(attr)) return null;
            var format = mesh.GetVertexAttributeFormat(attr);
            if ((format != VertexAttributeFormat.Float32 && format != VertexAttributeFormat.Float16) ||
                mesh.GetVertexAttributeDimension(attr) < width) throw new NotSupportedException(mesh + ": " + attr);
            int stream = mesh.GetVertexAttributeStream(attr), stride = mesh.GetVertexBufferStride(stream);
            int offset = mesh.GetVertexAttributeOffset(attr);
            var values = new float[mesh.vertexCount * width];
            for (int i = 0; i < mesh.vertexCount; i++, offset += stride)
                for (int j = 0; j < width; j++) values[i*width+j] = format == VertexAttributeFormat.Float32
                    ? BitConverter.ToSingle(streams[stream], offset + 4*j)
                    : Mathf.HalfToFloat(BitConverter.ToUInt16(streams[stream], offset + 2*j));
            return Encode(values);
        }

        int Model(Mesh mesh, MeshRenderer renderer) {
            int id;
            if (meshes.TryGetValue(mesh, out id)) return id;
            if (measure) {
                // Export bounds and a primitive category only. No vertex,
                // index or UV data is read in the measurement pass.
                var size = mesh.bounds.size;
                string shape = renderer.GetComponent<SphereCollider>() ? "sphere" :
                    renderer.GetComponent<MeshCollider>() && Mathf.Abs(size.x-size.z) < .2f*size.x && size.y > .001f ? "drum" : "box";
                id = meshes[mesh] = scene.meshes.Count;
                scene.meshes.Add(new Geometry { primitive=shape, center=mesh.bounds.center, size=size });
                return id;
            }
            var streams = new byte[mesh.vertexBufferCount][];
            for (int i = 0; i < streams.Length; i++) using (var buffer = mesh.GetVertexBuffer(i)) {
                streams[i] = new byte[buffer.count * buffer.stride];
                buffer.GetData(streams[i]);
            }
            var indices = new List<int>();
            var counts = new int[mesh.subMeshCount];
            using (var buffer = mesh.GetIndexBuffer()) {
                var bytes = new byte[buffer.count * buffer.stride];
                buffer.GetData(bytes);
                for (int i = 0; i < counts.Length; i++) {
                    var sub = mesh.GetSubMesh(i);
                    if (sub.topology != MeshTopology.Triangles) throw new NotSupportedException(mesh.name);
                    counts[i] = sub.indexCount;
                    for (int j = sub.indexStart; j < sub.indexStart + sub.indexCount; j++)
                        indices.Add(sub.baseVertex + (mesh.indexFormat == IndexFormat.UInt16
                            ? BitConverter.ToUInt16(bytes, j*2) : BitConverter.ToInt32(bytes, j*4)));
                }
            }
            id = meshes[mesh] = scene.meshes.Count;
            scene.meshes.Add(new Geometry { positions = Attribute(mesh, streams, VertexAttribute.Position, 3),
                normals = Attribute(mesh, streams, VertexAttribute.Normal, 3), uv = Attribute(mesh, streams, VertexAttribute.TexCoord0, 2),
                indices = Encode(indices.ToArray()), counts = counts });
            return id;
        }

        static Texture2D Read(RenderTexture target) {
            var previous = RenderTexture.active;
            RenderTexture.active = target;
            var image = new Texture2D(target.width, target.height, TextureFormat.RGBA32, false);
            image.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
            RenderTexture.active = previous;
            RenderTexture.ReleaseTemporary(target);
            return image;
        }

        static byte[] Pixels(RenderTexture target, bool opaque) {
            var image = Read(target);
            var result = opaque ? image.EncodeToJPG(92) : image.EncodeToPNG();
            Destroy(image);
            return result;
        }

        static byte[] Render(Camera cam, int width, int height, bool opaque) {
            var previous = cam.targetTexture;
            var target = RenderTexture.GetTemporary(width, height, 24);
            cam.targetTexture = target;
            cam.Render();
            cam.targetTexture = previous;
            return Pixels(target, opaque);
        }

        int Image(Texture source) {
            if (!source) return -1;
            int id;
            if (textures.TryGetValue(source, out id)) return id;
            var target = RenderTexture.GetTemporary(source.width, source.height, 0);
            var previous = RenderTexture.active;
            Graphics.Blit(source, target);
            RenderTexture.active = previous;
            id = textures[source] = scene.textures.Count;
            scene.textures.Add(Convert.ToBase64String(Pixels(target, false)));
            return id;
        }

        // Reduce a GPU surface to a single tint, even if the source
        // texture is compressed or has no readable CPU copy.
        static Color Average(RenderTexture target) {
            var image = Read(target);
            var sum = Color.clear;
            foreach (var c in image.GetPixels()) sum += c;
            var result = sum / (image.width * image.height);
            Destroy(image);
            return result;
        }

        int SurfaceId(Material mat) {
            int id;
            if (materials.TryGetValue(mat, out id)) return id;
            id = materials[mat] = scene.materials.Count;
            var tint = mat.color;
            if (measure && mat.mainTexture) {
                var previous = RenderTexture.active;
                var target = RenderTexture.GetTemporary(16,16,0);
                Graphics.Blit(mat.mainTexture, target);
                RenderTexture.active = previous;
                tint *= Average(target);
            }
            scene.materials.Add(new Finish { color = tint, texture = measure ? -1 : Image(mat.mainTexture),
                repeat = mat.mainTextureScale, offset = mat.mainTextureOffset, unlit = mat.shader.name.EndsWith("/Unlit"),
                metallic = mat.HasProperty("_Metallic") ? mat.GetFloat("_Metallic") : 0,
                smoothness = mat.HasProperty("_Smoothness") ? mat.GetFloat("_Smoothness") : 0 });
            return id;
        }

        // Render only the sky. This also works for shader-generated skies
        // without a source panorama. Three's cube loader reverses X, and
        // Unity's forward direction is the browser's negative Z.
        void Sky() {
            var cam = new GameObject().AddComponent<Camera>();
            cam.enabled = false; cam.fieldOfView = 90; cam.cullingMask = 0;
            cam.clearFlags = CameraClearFlags.Skybox;
            if (measure) {
                cam.targetTexture = RenderTexture.GetTemporary(16,16,24);
                cam.Render();
                var target = cam.targetTexture;
                cam.targetTexture = null;
                scene.background = Average(target);
                Destroy(cam.gameObject);
                return;
            }
            var directions = new[] { Vector3.left, Vector3.right, Vector3.up, Vector3.down, Vector3.back, Vector3.forward };
            scene.sky = Array.ConvertAll(directions, d => {
                cam.transform.rotation = Quaternion.LookRotation(d, d.y == 0 ? Vector3.up : Vector3.forward*d.y);
                return Convert.ToBase64String(Render(cam, 256, 256, true));
            });
            Destroy(cam.gameObject);
        }

        // Bake splat layers in world space, not from the player's viewpoint.
        // Nested patches keep detail near the action without exporting every
        // distant terrain texel. Height samples preserve parallax.
        void Landscape() {
            var tiles = Terrain.activeTerrains;
            if (tiles.Length == 0) return;
            var layers = Array.ConvertAll(tiles, t => t.gameObject.layer);
            var distances = Array.ConvertAll(tiles, t => t.basemapDistance);
            var bounds = new Bounds(tiles[0].transform.position, Vector3.zero);
            foreach (var tile in tiles) {
                tile.gameObject.layer = 31;
                bounds.Encapsulate(tile.transform.position);
                bounds.Encapsulate(tile.transform.position + tile.terrainData.size);
            }
            var cam = new GameObject().AddComponent<Camera>();
            cam.enabled = false; cam.orthographic = true; cam.cullingMask = 1 << 31;
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.transform.SetPositionAndRotation(bounds.center + Vector3.up*(bounds.extents.y + 100), Quaternion.Euler(90,0,0));
            cam.farClipPlane = bounds.size.y + 200;
            bool fog = RenderSettings.fog;
            RenderSettings.fog = false;
            float span = Mathf.Max(bounds.size.x, bounds.size.z);
            for (float size = span; size >= span/64; size /= 8) {
                const int n = 128;
                var heights = new float[(n+1)*(n+1)];
                foreach (var tile in tiles) {
                    if (size < span) tile.basemapDistance = span;
                    var data = tile.terrainData;
                    var p = bounds.center - tile.transform.position;
                    for (int j = 0; j <= n; j++) for (int i = 0; i <= n; i++) {
                        float x = (p.x + size*(i/(float)n-.5f))/data.size.x;
                        float z = (p.z + size*(.5f-j/(float)n))/data.size.z;
                        if (x >= 0 && x <= 1 && z >= 0 && z <= 1)
                            heights[j*(n+1)+i] = tile.transform.position.y + data.GetInterpolatedHeight(x,z);
                    }
                }
                cam.orthographicSize = size/2;
                scene.terrain.Add(new Patch { center = bounds.center, size = size, heights = Encode(heights),
                    image = Convert.ToBase64String(Render(cam, 1024, 1024, true)) });
            }
            RenderSettings.fog = fog;
            Destroy(cam.gameObject);
            for (int i = 0; i < tiles.Length; i++) {
                tiles[i].gameObject.layer = layers[i];
                tiles[i].basemapDistance = distances[i];
            }
        }

        static float[] Matrix(Matrix4x4 m) {
            var values = new float[16];
            for (int i = 0; i < 16; i++) values[i] = m[i];
            return values;
        }

        void Capture(Camera cam) {
            scene.near = cam.nearClipPlane; scene.far = cam.farClipPlane; scene.fov = cam.fieldOfView;
            scene.ortho = cam.orthographic ? cam.orthographicSize : 0;
            scene.background = cam.backgroundColor; scene.ambient = RenderSettings.ambientLight;
            scene.fog = RenderSettings.fogColor;
            if (RenderSettings.fog) scene.density = RenderSettings.fogDensity;
            if (RenderSettings.skybox && cam.clearFlags == CameraClearFlags.Skybox) Sky();
            bodies = FindObjectsByType<Rigidbody>(FindObjectsSortMode.None);
            scene.bodies = Array.ConvertAll(bodies, b => b.position);
#if VECTOR
            scene.eye = cam.transform.position;
            if (opening != null && opening.Count == bodies.Length && Array.TrueForAll(bodies, opening.ContainsKey))
                scene.opening = Array.ConvertAll(bodies, b => opening[b]);
#endif
            foreach (var r in FindObjectsByType<MeshRenderer>(FindObjectsSortMode.None)) {
                var filter = r.GetComponent<MeshFilter>();
                if (!r.enabled || !filter || !filter.sharedMesh || (cam.cullingMask & (1 << r.gameObject.layer)) == 0) continue;
                if (measure && r.sharedMaterial && r.sharedMaterial.color.a == 0) continue;
                var body = r.GetComponentInParent<Rigidbody>();
                var m = r.localToWorldMatrix;
                var world = body && !measure ? Matrix(m) : null;
                // Remove exactly the interpolated position and rotation, not
                // scale: the simulation only publishes rigid poses.
                if (body) m = Matrix4x4.TRS(body.transform.position, body.transform.rotation, Vector3.one).inverse * m;
                scene.instances.Add(new Instance { mesh = Model(filter.sharedMesh, r), body = Array.IndexOf(bodies, body),
                    matrix = Matrix(m), world = world, materials = Array.ConvertAll(r.sharedMaterials, SurfaceId),
                    cast = r.shadowCastingMode != ShadowCastingMode.Off, receive = r.receiveShadows });
                renderers.Add(r);
            }
            foreach (var l in FindObjectsByType<Light>(FindObjectsSortMode.None)) {
                if (!l.enabled || l.intensity == 0 || (l.type != LightType.Directional && l.type != LightType.Point)) continue;
                scene.lights.Add(new Lamp { sun = l.type == LightType.Directional, position = l.transform.position,
                    direction = l.transform.forward, color = l.color, intensity = l.intensity, range = l.range,
                    shadows = l.shadows != LightShadows.None });
            }
            if (!measure) Landscape();
        }

        // For a single subject, sample camera and detached indicators along
        // the desktop path. Playback indexes this path by pose, never time.
        void SampleView(Camera cam) {
            var p = bodies[0].position;
            var view = new Follow { anchor = p, offset = cam.transform.position - p, rotation = cam.transform.rotation };
            for (int i = 0; i < renderers.Count; i++) {
                if (scene.instances[i].body >= 0) continue;
                var r = renderers[i];
                if (!r || !r.enabled || !r.gameObject.activeInHierarchy) {
                    view.changes.Add(new Change { index = i });
                } else {
                    var matrix = Matrix(r.localToWorldMatrix);
                    for (int j = 0; j < 16; j++) if (matrix[j] != scene.instances[i].matrix[j]) {
                        view.changes.Add(new Change { index = i, matrix = matrix });
                        break;
                    }
                }
            }
            scene.follow.Add(view);
        }

        void LateUpdate() {
            int tick = ++frame - start;
            // Replay the author's inputs before sampling the selected view.
            // LateUpdate supplies the following frame's controls.
            ReadKeys(tape, tick);
#if VECTOR
            // Keep the object references, not a second ordering of the
            // same scene after contacts have changed the actors' poses.
            if (tick == 0 && lead > 0) {
                opening = new Dictionary<Rigidbody, Vector3>();
                foreach (var b in FindObjectsByType<Rigidbody>(FindObjectsSortMode.None)) opening.Add(b, b.position);
            }
#endif
            tick -= lead;
            if (tick < 0) return;
            try {
                // Reference pixels stay outside the cut. Reserve a later view
                // for checks independently of any calibration samples.
                if (!measure && tick == 0) {
                    var cam = Camera.main;
#if VECTOR
                    // The cut reuses one draw list as the camera turns.
                    // Widen only visibility, not the projection on screen.
                    if (!cam.orthographic && Terrain.activeTerrains.Length == 0) {
                        cam.cullingMatrix = Matrix4x4.Scale(new Vector3(.4f,.4f,1)) * cam.cullingMatrix;
                    }
#endif
                    File.WriteAllBytes("camera.png", Render(cam, 640, 400, false));
#if VECTOR
                    cam.ResetCullingMatrix();
#endif
                }
                if (samples != null) {
                    if (tick == 70) File.WriteAllBytes("approach.png", Render(Camera.main, 640, 400, false));
                    else if (tick > 0 && Array.IndexOf(samples.Split(','), tick.ToString()) >= 0)
                        Render(Camera.main, 640, 400, false);
                    if (tick < followTicks) return;
                    Application.Quit();
                    return;
                }
                if (tick == 0) Capture(Camera.main);
#if VECTOR
                if (!measure && tick == Math.Min(70, followTicks))
                    File.WriteAllBytes("approach.png", Render(Camera.main, 640, 400, false));
#endif
                if (followTicks > 0) {
                    if (bodies.Length == 1 && bodies[0] && (tick % 4 == 0 || tick == followTicks)) SampleView(Camera.main);
                    if (tick < followTicks) return;
                }
                File.WriteAllText("world.json", scene.Json());
                Application.Quit();
            } catch (Exception e) {
                Debug.LogException(e);
                Application.Quit(1);
            }
        }
    }
}
