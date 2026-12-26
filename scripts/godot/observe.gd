extends SceneTree

var actions = []
var bodies = {}
var monitors = {}
var spawned := 0
var tick := 0
var score
var stream

func _initialize():
	stream = FileAccess.open("user://exchange", FileAccess.WRITE)
	actions = InputMap.get_actions().filter(func(a): return not a.begins_with("ui_"))
	node_added.connect(added)
	node_removed.connect(removed)
	seed(41)
	change_scene_to_file(ProjectSettings.get_setting("application/run/main_scene"))

func added(node):
	if node is CharacterBody3D:
		bodies[node] = spawned
		spawned += 1
	if node is VisibleOnScreenNotifier3D:
		monitors[node] = false
	if "score" in node:
		score = node

func removed(node):
	bodies.erase(node)
	monitors.erase(node)

func _physics_process(_dt):
	tick += 1
	var keys = OS.get_environment("CUT_KEYS").unicode_at(0) - 48
	for i in actions.size():
		if keys & (1 << i):
			Input.action_press(actions[i])
		else:
			Input.action_release(actions[i])
	return false

# The headless renderer never sends visibility signals. Use the camera's
# clipping planes and each notifier's bounds. The game handles the exit.
func visibility():
	var planes = root.get_camera_3d().get_frustum()
	for node in monitors:
		var box: AABB = node.global_transform * node.aabb
		var visible := true
		for plane in planes:
			if plane.distance_to(box.get_center()) > plane.normal.abs().dot(box.size) * 0.5:
				visible = false
				break
		if visible != monitors[node]:
			monitors[node] = visible
			if visible:
				node.screen_entered.emit()
			else:
				node.screen_exited.emit()

func _process(_dt):
	if not current_scene:
		return false
	visibility()
	var data = PackedVector3Array()
	data.append(Vector3(1234567, tick, score.score))
	data.append(Vector3(bodies.size(), spawned, 0))
	for body in bodies:
		var pivot = body.get_child(0)
		data.append(Vector3(bodies[body], 0, 0))
		data.append(body.global_position)
		data.append(body.velocity)
		data.append(pivot.global_rotation)
		data.append(pivot.get_child(0).global_position)
	stream.store_buffer(data.to_byte_array())
	if tick == 70:
		var camera = root.get_camera_3d()
		var p = camera.global_position
		var r = camera.global_rotation
		var walls = []
		for node in current_scene.find_children("*", "CollisionShape3D", true, false):
			if node.shape is WorldBoundaryShape3D:
				walls.append([node.global_position.x, node.global_position.z])
		var meta = FileAccess.open(OS.get_environment("HOME").path_join("stage.json"), FileAccess.WRITE)
		meta.store_string(JSON.stringify({"actions": actions, "tick": tick, "walls": walls,
			"frame": data.to_byte_array().to_float32_array(),
			"camera": [p.x, p.y, p.z, r.x, r.y, r.z], "size": camera.size}))
		OS.set_environment("CUT_ARM", "1")
	return false
