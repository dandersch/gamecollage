extends SceneTree

# A separate render-only launch. Feed it the observation at the cut, not
# the animation time or random state of this second process.
var pose: PackedVector3Array
var tick := 0

func _initialize():
	seed(41)
	pose = FileAccess.get_file_as_bytes(OS.get_environment("HOME").path_join("pose.bin")).to_vector3_array()
	root.canvas_cull_mask = 0 # the player supplies the live HUD
	RenderingServer.directional_shadow_atlas_set_size(1024, true)
	change_scene_to_file(ProjectSettings.get_setting("application/run/main_scene"))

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
	tick += 1
	if tick != 35:
		return false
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
		node.global_transform = transform_at(i)
		node.reset_physics_interpolation()
		i += 4
	if i != pose.size():
		push_error("Graphics launch has a different mesh count")
		quit(1)
	for grid in root.find_children("*", "GridMap", true, false):
		if grid.is_visible_in_tree():
			batch_grid(grid)
	return false
