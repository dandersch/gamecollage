// The Windows-only Steam achievement plugin otherwise aborts game manager
// initialization before it sets up audio and player controls.
const enc = new TextEncoder();
engine.preloadFile(
  enc.encode('[remap]\npath="res://no_achievements.gd"\n'),
  "addons/godotsteam/godotsteam.gdns.remap",
);
engine.preloadFile(
  enc.encode(`extends Reference
func steamInit():
    return false
func setAchievement(_id):
    return false
func storeStats():
    return false
`),
  "no_achievements.gd",
);

// Read the live KinematicBody, not the stationary player spawn marker.
engine.preloadFile(
  enc.encode('[autoload]\nCollageObserver="*res://observer.gd"\n'),
  "override.cfg",
);
engine.preloadFile(
  enc.encode(`extends Node
var actor
var tick = 0
var browser = JavaScript.get_interface("window")
var channels = []
var streams = {}
func observe(node):
    if node is AudioStreamPlayer:
        channels.append(node)
        node.connect("tree_exiting", self, "forget", [node])
func forget(node):
    channels.erase(node)
func scan(node):
    observe(node)
    for child in node.get_children(): scan(child)
func _ready():
    # Direct launches bypass mission selection. The default index is HQ.
    var mission = Global.LEVEL_META.find("${GODOT_CONFIG.args.at(-1).replace(/\.tscn$/, ".json")}")
    if mission >= 0: Global.CURRENT_LEVEL = mission
    scan(get_tree().root)
    get_tree().connect("node_added", self, "observe")
func _physics_process(_delta):
    for channel in channels:
        if not is_instance_valid(channel) or not channel.stream: continue
        var stream = channel.stream
        if (stream is AudioStreamOGGVorbis or stream.resource_name == "collage:omitted") and not streams.has(stream):
            streams[stream] = true
            browser.sceneStream(stream.resource_path, stream.resource_name)
    var scene = get_tree().current_scene
    if not scene: return
    if not is_instance_valid(actor):
        var spawn = scene.find_node("*_Player", true, false)
        if not spawn: return
        actor = spawn.get_node_or_null("Player")
        if not actor: return
    tick += 1
    var pos = actor.global_transform.origin
    browser.sceneTick(tick, scene.filename, pos.x, pos.y, pos.z, actor.health, Global.CURRENT_LEVEL)
`),
  "observer.gd",
);
let bounds, sceneError;
const streams = new Set();
window.sceneStream = (path, name) => {
  streams.add(path);
  if (name === "collage:omitted") sceneError = `Missing music: ${path}`;
};
window.sceneTick = (tick, scene, x, y, z, health, mission) => {
  const position = [x, y, z];
  if (window.packSeeks) {
    if (window.sceneState?.scene !== scene) bounds = [position.slice(), position.slice()];
    position.forEach((v, i) => {
      bounds[0][i] = Math.min(bounds[0][i], v);
      bounds[1][i] = Math.max(bounds[1][i], v);
    });
  }
  window.sceneState = { tick, scene, mission, position, health, error: sceneError, music: [...streams] };
};
if (window.packSeeks) {
  window.resetBounds = () => {
    const { position } = window.sceneState;
    bounds = [position.slice(), position.slice()];
  };
  window.packTrace = () => ({
    scene: window.sceneState.scene,
    bounds,
    music: [...streams],
    sha256: window.packDigest,
    seeks: [...window.packSeeks],
  });
}

// The desktop game tries to capture the pointer before the first gesture.
const canvas = document.getElementById("canvas");
const lock = canvas.requestPointerLock?.bind(canvas);
canvas.requestPointerLock = () => {
  if (navigator.userActivation?.isActive === false) return;
  return lock?.()?.catch(error => console.warn("Mouse capture unavailable", error));
};
canvas.addEventListener("click", () => {
  if (!document.pointerLockElement) canvas.requestPointerLock();
});
