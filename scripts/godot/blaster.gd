extends SceneTree

# External observer for the compiled Kenney FPS pack. Everything below is
# read from the live tree or its resources. Godot still drives the scene.
const Ogg = preload("audio.gd")
const ACTIONS = [&"move_right", &"move_left", &"move_forward", &"move_back", &"jump", &"shoot", &"weapon_toggle"]
var tick := 0
var stream
var player
var enemies
var audio
var sounds = []
var effects = {}
var moving = []
var geometries = {}
var stage = {"mesh": [], "world": [], "weapons": [], "sprites": []}

func _initialize():
	seed(41)
	stream = FileAccess.open("user://exchange", FileAccess.WRITE)
	change_scene_to_file(ProjectSettings.get_setting("application/run/main_scene"))
	node_added.connect(func(node):
		if node is AnimatedSprite3D:
			effects[node] = 2 if node.get_parent() == root else (0 if node.get_parent() is Camera3D else 1))
	node_removed.connect(func(node): effects.erase(node))
	for file in ResourceLoader.list_directory("res://sounds"):
		sounds.append("res://sounds/" + file)

func _physics_process(_dt):
	tick += 1
	if tick < 3:
		return false
	if not player:
		player = current_scene.find_children("*", "CharacterBody3D", true, false)[0]
		enemies = current_scene.find_children("*", "Area3D", true, false)
		audio = root.get_node("Audio")
		# Drain the game's one-shot queue into Web Audio instead of
		# waiting for a mixer thread which isn't part of this cut.
		audio.set_process(false)
	var keys = OS.get_environment("CUT_KEYS").hex_to_int()
	for i in ACTIONS.size():
		if keys & (1 << i):
			Input.action_press(ACTIONS[i])
		else:
			Input.action_release(ACTIONS[i])
	# Two signed 12-bit relative axes above the low byte of buttons.
	if keys >> 8:
		var event = InputEventMouseMotion.new()
		event.relative = Vector2((((keys >> 8) + 2048) & 4095) - 2048, (((keys >> 20) + 2048) & 4095) - 2048)
		event.screen_relative = event.relative
		root.push_input(event, true)
	return false

func texture(tex, width = 0):
	if not tex:
		return null
	# AtlasTexture.get_image() tries to crop before it decompresses.
	var img: Image = (tex.atlas if tex is AtlasTexture else tex).get_image()
	if img.is_compressed():
		img.decompress()
	if tex is AtlasTexture:
		img = img.get_region(Rect2i(tex.region))
	if width and img.get_width() > width:
		img.resize(width, width / 2, Image.INTERPOLATE_LANCZOS)
	return Marshalls.raw_to_base64(img.save_png_to_buffer())

func transform(data: PackedVector3Array, t: Transform3D):
	data.append(t.basis.x)
	data.append(t.basis.y)
	data.append(t.basis.z)
	data.append(t.origin)

func draw(node, matrix: Transform3D):
	var mesh = node.mesh
	if not geometries.has(mesh):
		var arrays = mesh.surface_get_arrays(0)
		if not stage.has("atlas"):
			stage.atlas = texture(node.get_active_material(0).albedo_texture)
		geometries[mesh] = geometries.size()
		var buffers = []
		for index in [Mesh.ARRAY_VERTEX, Mesh.ARRAY_NORMAL, Mesh.ARRAY_TEX_UV, Mesh.ARRAY_INDEX]:
			buffers.append(Marshalls.raw_to_base64(arrays[index].to_byte_array()))
		stage.mesh.append(buffers)
	var data = PackedVector3Array()
	transform(data, matrix)
	return {"id": geometries[mesh], "matrix": data.to_byte_array().to_float32_array()}

func sprite(node):
	var images = []
	var frames = node.sprite_frames
	for i in frames.get_frame_count(node.animation):
		images.append(texture(frames.get_frame_texture(node.animation, i)))
	stage.sprites.append({"images": images, "pixel": node.pixel_size})

func capture():
	var camera = player.camera
	stage.fov = camera.fov
	stage.itemFov = player.container.get_parent().fov
	stage.sensitivity = player.mouse_sensitivity
	stage.enemies = enemies.size()
	stage.actions = ACTIONS
	stage.tick = tick
	var light = current_scene.find_children("*", "DirectionalLight3D", true, false)[0]
	var direction = light.global_basis.z
	stage.light = [direction.x, direction.y, direction.z]
	var env = current_scene.find_children("*", "WorldEnvironment", true, false)[0].environment
	stage.sky = texture(env.sky.sky_material.panorama, 1024)
	stage.ambient = env.ambient_light_color.to_html(false)
	for node in current_scene.find_children("*", "MeshInstance3D", true, false):
		if not node.mesh or player.is_ancestor_of(node):
			continue
		var instance = draw(node, node.global_transform)
		if not current_scene.get_node("Level").is_ancestor_of(node):
			instance.slot = moving.size()
			moving.append(node)
		stage.world.append(instance)
	for weapon in player.weapons:
		var model = weapon.model.instantiate()
		model.position = weapon.position
		model.rotation_degrees = weapon.rotation
		var parts = []
		for node in model.find_children("*", "MeshInstance3D", true, false):
			var parent = node.get_parent()
			var matrix = node.transform
			while parent:
				matrix = parent.transform * matrix
				parent = parent.get_parent()
			parts.append(draw(node, matrix))
		stage.weapons.append({"parts": parts, "crosshair": texture(weapon.crosshair)})
		model.free()
	sprite(player.muzzle)
	sprite(enemies[0].muzzle_a)
	var hit = load("res://objects/impact.tscn").instantiate()
	sprite(hit)
	hit.free()
	stage.sounds = Ogg.extract(sounds)
	stage.walk = sounds.find(player.sound_footsteps.stream.resource_path)

func _process(_dt):
	if tick < 3:
		return false
	if tick == 35:
		capture()
	var data = PackedVector3Array()
	data.append(Vector3(1234568, tick, 0))
	var cue = sounds.find(audio.queue.pop_front()) + 1 if audio.queue else 0
	# Preserve the mixer's one pitch draw per queued clip. Other game
	# systems use the same random stream for recoil and spread.
	data.append(Vector3(player.health, player.weapon_index, int(player.blaster_cooldown.is_stopped())))
	data.append(Vector3(cue, randf_range(.9, 1.1) if cue else 0, player.sound_footsteps.stream_paused))
	data.append(player.camera.global_position)
	data.append(player.camera.global_rotation)
	for enemy in enemies:
		data.append(Vector3(enemy.health if is_instance_valid(enemy) else -1, 0, 0))
	transform(data, player.container.global_transform)
	for node in moving:
		transform(data, node.global_transform if is_instance_valid(node) else Transform3D(Basis.IDENTITY.scaled(Vector3.ZERO), Vector3.ZERO))
	for node in effects:
		if node.sprite_frames.get_frame_texture(node.animation, node.frame):
			data.append(Vector3(effects[node], node.frame, 0))
			transform(data, node.global_transform)
	data[0].z = data.size() * 3
	stream.store_buffer(data.to_byte_array())
	if tick == 35:
		stage.frame = data.to_byte_array().to_float32_array()
		var meta = FileAccess.open(OS.get_environment("HOME").path_join("stage.json"), FileAccess.WRITE)
		meta.store_string(JSON.stringify(stage))
		OS.set_environment("CUT_ARM", "1")
	return false
