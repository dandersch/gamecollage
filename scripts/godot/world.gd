extends SceneTree

# A scene-tree boundary for 3D packs with one identifiable player body.
# No node paths, script properties, asset names or action names are inputs.
const Ogg = preload("audio.gd")
const KEYS = [[KEY_D, KEY_RIGHT], [KEY_A, KEY_LEFT], [KEY_W, KEY_UP], [KEY_S, KEY_DOWN], [KEY_SPACE], [KEY_SHIFT]]
const HIDDEN = Transform3D(Basis(Vector3.ZERO, Vector3.ZERO, Vector3.ZERO), Vector3.ZERO)
var stream
var tick := 0
var sent_input := false
var stage = {"mesh": [], "world": [], "textures": [], "actions": []}
var geometries = {}
var textures = {}
var resources = []
var instances = []
var audio = []
var body
var counter
var discover = OS.get_environment("CUT_GPU") == "memory"
var floor_y := INF

func _initialize():
	seed(41)
	stream = FileAccess.open("user://exchange", FileAccess.WRITE)
	for bindings in KEYS:
		var actions = []
		# Arrows can orbit a camera independently of WASD. Only use them
		# when there is no primary binding for this direction.
		for key in bindings:
			for action in InputMap.get_actions():
				if action.begins_with("ui_"):
					continue
				for event in InputMap.action_get_events(action):
					if event is InputEventKey and key in [event.physical_keycode, event.keycode]:
						actions.append(action)
						break
			if actions:
				break
		stage.actions.append(actions)
	change_scene_to_file(ProjectSettings.get_setting("application/run/main_scene"))

func _physics_process(_dt):
	# One input per 60 Hz frame. Held actions survive a second physics
	# step, but sending the mouse delta twice would double the turn.
	if sent_input:
		return false
	sent_input = true
	var keys = OS.get_environment("CUT_KEYS").hex_to_int()
	for i in KEYS.size():
		for action in stage.actions[i]:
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

func image(texture, limit = 0):
	var img: Image = texture.get_image()
	if img.is_compressed():
		img.decompress()
	if limit and img.get_width() > limit:
		img.resize(limit, limit / 2, Image.INTERPOLATE_LANCZOS)
	return Marshalls.raw_to_base64(img.save_png_to_buffer())

func matrix(data: PackedVector3Array, t: Transform3D):
	data.append(t.basis.x)
	data.append(t.basis.y)
	data.append(t.basis.z)
	data.append(t.origin)

func draw(mesh, transform: Transform3D, node = null):
	if not geometries.has(mesh):
		var surfaces = []
		for i in mesh.get_surface_count():
			var arrays = mesh.surface_get_arrays(i)
			var buffers = []
			for index in [Mesh.ARRAY_VERTEX, Mesh.ARRAY_NORMAL, Mesh.ARRAY_TEX_UV, Mesh.ARRAY_INDEX]:
				buffers.append(Marshalls.raw_to_base64(arrays[index].to_byte_array()) if arrays[index] != null else "")
			surfaces.append(stage.mesh.size())
			stage.mesh.append(buffers)
		geometries[mesh] = surfaces
	var data = PackedVector3Array()
	matrix(data, transform)
	for i in mesh.get_surface_count():
		var mat = node.get_active_material(i) if node else mesh.surface_get_material(i)
		if not mat:
			mat = StandardMaterial3D.new()
		if not mat is BaseMaterial3D:
			push_error("Custom shaders need a material adapter")
			quit(1)
			return
		var item = {"id": geometries[mesh][i], "color": mat.albedo_color.to_html(false)}
		var tex = mat.albedo_texture
		if tex:
			if not textures.has(tex):
				textures[tex] = textures.size()
				stage.textures.append(image(tex))
			item.map = textures[tex]
			if mat.uv1_triplanar:
				item.triplanar = [mat.uv1_scale.x, mat.uv1_scale.y, mat.uv1_scale.z,
					mat.uv1_offset.x, mat.uv1_offset.y, mat.uv1_offset.z]
		if node:
			item.slot = instances.size()
		else:
			item.matrix = data.to_byte_array().to_float32_array()
		stage.world.append(item)
	if node:
		instances.append(node)

func reserve_props(capacity):
	# The mesh view and audio offset are fixed at the cut. Reserve hidden
	# transforms for copies of loose props, sharing their original artwork.
	var props = {}
	for part in stage.world:
		if not part.has("slot"):
			continue
		var node = instances[part.slot]
		if node.get_parent() is RigidBody3D and node.get_parent() != body and node.mesh.get_surface_count() == 1:
			props.get_or_add([node.mesh, node.get_active_material(0)], []).append(part)
	if not props:
		return
	var groups = props.values()
	for i in mini(capacity - instances.size(), 16):
		var group = groups[i % groups.size()]
		var copy = group[0].duplicate()
		copy.slot = instances.size()
		group.append(copy)
		stage.world.append(copy)
		instances.append(null)
	node_added.connect(func(node):
		if not (node is MeshInstance3D and node.get_parent() is RigidBody3D and node.mesh):
			return
		if node.mesh.get_surface_count() != 1 or node in instances:
			return
		for part in props.get([node.mesh, node.get_active_material(0)], []):
			if not is_instance_valid(instances[part.slot]):
				instances[part.slot] = node
				break)

func capture():
	var gpu = OS.has_environment("CUT_GPU")
	stage.title = ProjectSettings.get_setting("application/config/name")
	stage.tick = tick
	stage.background = RenderingServer.get_default_clear_color().to_html(false)
	stage.ambient = "aaaaaa"
	stage.light = [0, 1, 0]
	var camera = root.get_camera_3d()
	if Engine.physics_ticks_per_second not in [60, 120] or (not discover and (not camera or camera.projection != Camera3D.PROJECTION_PERSPECTIVE)):
		push_error("Expected 60 or 120 Hz physics and a perspective camera at the cut")
		quit(1)
		return false
	var bodies = []
	for node in root.find_children("*", "", true, false):
		if node is StaticBody3D:
			floor_y = minf(floor_y, node.global_position.y)
		if node is CharacterBody3D or node is RigidBody3D:
			bodies.append(node)
		if node is Label and node.text.is_valid_int():
			counter = node
		if node is AudioStreamPlayer or node is AudioStreamPlayer3D:
			audio.append(node)
		if gpu:
			# Geometry, shaders and textures come from the driver. Only
			# motion and visibility need to survive in the simulation.
			if not discover and node is MeshInstance3D and node.mesh:
				instances.append(node)
			continue
		if node is MeshInstance3D and node.mesh:
			draw(node.mesh, node.global_transform, node)
		if node is GridMap and node.is_visible_in_tree():
			var cells = node.get_meshes()
			for i in range(0, cells.size(), 2):
				draw(cells[i+1], node.global_transform * cells[i])
		if node is DirectionalLight3D:
			var sun = node.global_basis.z
			stage.light = [sun.x, sun.y, sun.z]
		if node is WorldEnvironment and node.environment:
			var env = node.environment
			stage.background = env.background_color.to_html(false)
			stage.ambient = env.ambient_light_color.to_html(false)
			if env.background_mode == Environment.BG_SKY and env.sky:
				var sky = env.sky.sky_material
				if sky is PanoramaSkyMaterial and sky.panorama:
					stage.sky = image(sky.panorama, 1024)
				elif sky is ProceduralSkyMaterial:
					stage.background = sky.sky_horizon_color.to_html(false)
					stage.zenith = sky.sky_top_color.to_html(false)
	# Lifts and loose props can use the same physics classes as the player.
	if bodies.size() > 1 and camera:
		bodies = bodies.filter(func(node): return node.is_ancestor_of(camera))
	if bodies.size() != 1:
		push_error("Expected one player body or a camera attached to exactly one of the bodies")
		quit(1)
		return false
	body = bodies[0]
	var capacity = floori((1023 - 21 - audio.size()*3) / 12.0)
	if (not discover and not (instances if gpu else stage.world)) or instances.size() > capacity:
		push_error("Expected a visible scene fitting the observation page")
		quit(1)
		return false
	if not gpu:
		reserve_props(capacity)
	stage.firstPerson = not discover and body.is_ancestor_of(camera) and body.global_position.distance_to(camera.global_position) < 2
	# Even keyboard-only games poll the X server for a visible cursor.
	# The recorder supplies all pointer motion through the input tape.
	if DisplayServer.get_name() == "X11":
		Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	# End a fall below the playfield before Godot unloads the scene.
	floor_y = minf(floor_y, body.global_position.y) - 4
	stage.slots = instances.size()
	stage.counter = counter != null
	# Hold references so a later one-shot can load from the resource cache
	# instead of opening the PCK after the desktop cutoff.
	for dir in ResourceLoader.list_directory("res://"):
		if dir.ends_with("/") and not dir.begins_with("."):
			for file in ResourceLoader.list_directory("res://" + dir):
				if file.ends_with(".ogg"):
					resources.append(load("res://" + dir + file))
	stage.sounds = Ogg.extract(resources.map(func(res): return res.resource_path))
	stage.loops = resources.map(func(res): return res.loop)
	return true

func _process(_dt):
	sent_input = false
	tick += 1
	if tick < 35:
		return false
	if tick == 35 and not capture():
		return true
	# Keep the observation layout stable, but do not query a camera when
	# the graphics pass will discover it independently.
	var camera = null if discover else root.get_camera_3d()
	var data = PackedVector3Array()
	data.append(Vector3(1234569, tick, 0))
	data.append(body.global_position)
	data.append(Vector3(0 if discover else camera.fov, int(counter.text) if counter else 0, body.global_position.y < floor_y))
	matrix(data, HIDDEN if discover else camera.global_transform)
	for node in instances:
		matrix(data, node.global_transform if is_instance_valid(node) and node.is_visible_in_tree() else HIDDEN)
	for node in audio:
		var id = resources.find(node.stream) if node.stream and not node.stream_paused else -1
		data.append(Vector3(id, node.pitch_scale, node.volume_db))
	data[0].z = data.size() * 3
	stream.store_buffer(data.to_byte_array())
	if tick == 35:
		stage.frame = data.to_byte_array().to_float32_array()
		var meta = FileAccess.open(OS.get_environment("HOME").path_join("stage.json"), FileAccess.WRITE)
		meta.store_string(JSON.stringify(stage))
		# Keep startup diagnostics, but the captured loop has no terminal.
		# Even a camera warning would make the Unix logger call isatty().
		Engine.print_error_messages = false
		OS.set_environment("CUT_ARM", "1")
	return false
