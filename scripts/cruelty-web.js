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
func _physics_process(_delta):
    var scene = get_tree().current_scene
    if not scene: return
    if not is_instance_valid(actor):
        var spawn = scene.find_node("*_Player", true, false)
        if not spawn: return
        actor = spawn.get_node_or_null("Player")
        if not actor: return
    tick += 1
    var pos = actor.global_transform.origin
    browser.sceneTick(tick, scene.filename, pos.x, pos.y, pos.z, actor.health)
`),
  "observer.gd",
);
let bounds;
window.sceneTick = (tick, scene, x, y, z, health) => {
  const position = [x, y, z];
  if (window.packSeeks) {
    if (window.sceneState?.scene !== scene) bounds = [position.slice(), position.slice()];
    position.forEach((v, i) => {
      bounds[0][i] = Math.min(bounds[0][i], v);
      bounds[1][i] = Math.max(bounds[1][i], v);
    });
  }
  window.sceneState = { tick, scene, position, health };
};
if (window.packSeeks) {
  window.packTrace = () => ({
    scene: window.sceneState.scene,
    bounds,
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
