// Standalone Godot 3 exports need no Steam shim or mission-specific globals.
const enc = new TextEncoder();
engine.preloadFile(enc.encode('[autoload]\nCollageObserver="*res://observer.gd"\n'), "override.cfg");
engine.preloadFile(enc.encode(`extends Node
var browser = JavaScript.get_interface("window")
var tick = 0
var waiting = 0
var choice = "__START_BUTTON__"
var player = "__PLAYER_PATH__"
func scan(scene, node, bodies, buttons):
    if node is KinematicBody or node is RigidBody:
        var p = node.global_transform.origin
        bodies[str(scene.get_path_to(node))] = [p.x, p.y, p.z]
    if node is BaseButton and node.is_visible_in_tree() and not node.disabled:
        buttons.append(str(scene.get_path_to(node)))
    for child in node.get_children(): scan(scene, child, bodies, buttons)
func _physics_process(_delta):
    var scene = get_tree().current_scene
    if not scene: return
    if choice:
        var button = scene.get_node_or_null(choice)
        if button is BaseButton and button.is_visible_in_tree() and not button.disabled:
            choice = ""
            waiting = 0
            button.call_deferred("emit_signal", "pressed")
        else:
            waiting += 1
            if waiting == 180: browser.missing("button", choice, scene.filename)
        return
    if not player:
        tick += 1
        if tick % 4 != 0: return
        var bodies = {}
        var buttons = []
        # A menu can add the playable world as a sibling instead of replacing itself.
        scan(scene, get_tree().root, bodies, buttons)
        browser.observeBodies(tick, ProjectSettings.get_setting("application/config/name"), scene.filename, JSON.print(bodies), JSON.print(buttons))
        return
    var actor = scene.get_node_or_null(player)
    if not actor is Spatial:
        waiting += 1
        if waiting == 180: browser.missing("Spatial", player, scene.filename)
        return
    waiting = 0
    var pos = actor.global_transform.origin
    tick += 1
    browser.sceneTick(tick, scene.filename, pos.x, pos.y, pos.z)
`), "observer.gd");
window.missing = (type, path, scene) => {
  window.sceneState = { error: `No ${type} at ${path} in ${scene}` };
};
window.observeBodies = (tick, game, scene, bodies, buttons) => {
  window.sceneState = { tick, game, scene, bodies: JSON.parse(bodies), buttons: JSON.parse(buttons) };
};
window.sceneTick = (tick, scene, x, y, z) => {
  window.sceneState = { tick, scene, position: [x, y, z] };
};
if (window.packSeeks) {
  window.packTrace = () => ({ scene: sceneState.scene, sha256: window.packDigest, seeks: [...window.packSeeks] });
}
