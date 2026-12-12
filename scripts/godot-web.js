// Standalone Godot 3 exports need no Steam shim or mission-specific globals.
const enc = new TextEncoder();
engine.preloadFile(enc.encode('[autoload]\nCollageObserver="*res://observer.gd"\n'), "override.cfg");
engine.preloadFile(enc.encode(`extends Node
var browser = JavaScript.get_interface("window")
var tick = 0
var waiting = 0
func _physics_process(_delta):
    var scene = get_tree().current_scene
    if not scene: return
    var actor = scene.get_node_or_null("__PLAYER_PATH__")
    if not actor is Spatial:
        waiting += 1
        if waiting == 180: browser.actorMissing(scene.filename)
        return
    waiting = 0
    var pos = actor.global_transform.origin
    tick += 1
    browser.sceneTick(tick, scene.filename, pos.x, pos.y, pos.z)
`), "observer.gd");
window.actorMissing = scene => {
  window.sceneState = { error: `No Spatial at __PLAYER_PATH__ in ${scene}` };
};
window.sceneTick = (tick, scene, x, y, z) => {
  window.sceneState = { tick, scene, position: [x, y, z] };
};
if (window.packSeeks) {
  window.packTrace = () => ({ scene: sceneState.scene, sha256: window.packDigest, seeks: [...window.packSeeks] });
}
