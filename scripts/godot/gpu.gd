extends SceneTree

# A separate graphics launch. Either drive it with input alone to discover
# transforms, or place the objects at a previously observed pose.
var pose: PackedVector3Array
var tape
var sent_input := false
var tick := 0

func _initialize():
	seed(41)
	var home = OS.get_environment("HOME")
	if FileAccess.file_exists(home.path_join("tape.json")):
		physics_interpolation = false
		tape = JSON.parse_string(FileAccess.get_file_as_string(home.path_join("tape.json")))
	else:
		pose = FileAccess.get_file_as_bytes(home.path_join("pose.bin")).to_vector3_array()
	root.canvas_cull_mask = 0 # the player supplies the live HUD
	RenderingServer.directional_shadow_atlas_set_size(1024, true)
	change_scene_to_file(ProjectSettings.get_setting("application/run/main_scene"))

func _physics_process(_dt):
	# Match world.gd even when the game steps physics twice per frame.
	if sent_input:
		return false
	sent_input = true
	var index = tick - 35
	if tape and index >= 0 and index < tape.keys.size():
		OS.set_environment("CUT_GRAPHICS_TICK", str(index+1))
		var keys = int(tape.keys[index])
		for i in tape.actions.size():
			for action in tape.actions[i]:
				if keys & (1 << i):
					Input.action_press(action)
				else:
					Input.action_release(action)
		if keys >> 8:
			var event = InputEventMouseMotion.new()
			event.relative = Vector2((((keys >> 8) + 2048) & 4095) - 2048, (((keys >> 20) + 2048) & 4095) - 2048)
			event.screen_relative = event.relative
			root.push_input(event, true)
	return false

func transform_at(i):
	return Transform3D(pose[i], pose[i+1], pose[i+2], pose[i+3])

# GridMap culls entire octants. Submit its original cell meshes as one
# expanded instance stream per mesh, including tiles behind the camera.
func batch_grid(grid):
	var cells = grid.get_meshes()
	var groups = {}
	for i in range(0, cells.size(), 2):
		groups.get_or_add(cells[i+1], []).append(cells[i])
	grid.hide()
	for mesh in groups:
		var batch = MultiMesh.new()
		batch.transform_format = MultiMesh.TRANSFORM_3D
		batch.mesh = mesh
		batch.instance_count = groups[mesh].size()
		for i in batch.instance_count:
			batch.set_instance_transform(i, groups[mesh][i])
		var node = MultiMeshInstance3D.new()
		node.multimesh = batch
		node.extra_cull_margin = 128
		root.add_child(node)
		node.global_transform = grid.global_transform

func _process(_dt):
	sent_input = false
	tick += 1
	if tick != (30 if tape else 35):
		return false
	if not tape:
		paused = true
		var camera = root.get_camera_3d()
		camera.global_transform = transform_at(3)
		camera.fov = pose[2].x
		camera.reset_physics_interpolation()
	var i := 7
	# Same traversal and slot order as world.gd. Expand bounds before the
	# capture so a later camera position can reveal initially offscreen draws.
	for node in root.find_children("*", "MeshInstance3D", true, false):
		if not node.mesh:
			continue
		node.extra_cull_margin = 128
		if not tape:
			node.global_transform = transform_at(i)
			node.reset_physics_interpolation()
			i += 4
	if not tape and i != pose.size():
		push_error("Graphics launch has a different mesh count")
		quit(1)
	for grid in root.find_children("*", "GridMap", true, false):
		if grid.is_visible_in_tree():
			batch_grid(grid)
	return false
