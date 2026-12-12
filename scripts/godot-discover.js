// Observe physics bodies before we know which one responds to the controls.
const enc = new TextEncoder();
engine.preloadFile(enc.encode('[autoload]\nCollageObserver="*res://observer.gd"\n'), "override.cfg");
engine.preloadFile(enc.encode(`extends Node
var browser = JavaScript.get_interface("window")
var tick = 0
func scan(scene, node, bodies):
    if node is KinematicBody or node is RigidBody:
        var p = node.global_transform.origin
        bodies[str(scene.get_path_to(node))] = [p.x, p.y, p.z]
    for child in node.get_children(): scan(scene, child, bodies)
func _physics_process(_delta):
    var scene = get_tree().current_scene
    if not scene: return
    tick += 1
    if tick % 4 != 0: return
    var bodies = {}
    scan(scene, scene, bodies)
    browser.observeBodies(tick, ProjectSettings.get_setting("application/config/name"), scene.filename, JSON.print(bodies))
`), "observer.gd");
window.observeBodies = (tick, game, scene, bodies) => {
  window.sceneState = { tick, game, scene, bodies: JSON.parse(bodies) };
};
