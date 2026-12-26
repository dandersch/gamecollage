# Godot keeps these clips' Vorbis packets grouped by page, but drops the Ogg framing.
static func extract(paths):
	var sounds = []
	for path in paths:
		var sequence = load(path).packet_sequence
		var pages = sequence.packet_data
		var granules = sequence.granule_positions
		var ogg = PackedByteArray()
		for i in pages.size():
			var page = "OggS".to_ascii_buffer()
			page.resize(27)
			page[4] = 0
			page[5] = 2 if i == 0 else (4 if i == pages.size() - 1 else 0)
			page.encode_u64(6, granules[i])
			page.encode_u32(14, path.hash())
			page.encode_u32(18, i)
			page.encode_u32(22, 0)
			# Each packet ends with a segment shorter than 255, even if empty.
			for packet in pages[i]:
				var size = packet.size()
				while size >= 255:
					page.append(255)
					size -= 255
				page.append(size)
			page[26] = page.size() - 27
			for packet in pages[i]:
				page.append_array(packet)
			# Ogg uses a non-reflected CRC-32 with a zero initial value.
			var crc := 0
			for byte in page:
				crc ^= byte << 24
				for bit in 8:
					crc = ((crc << 1) & 0xffffffff) ^ (0x04c11db7 if crc & 0x80000000 else 0)
			page.encode_u32(22, crc)
			ogg.append_array(page)
		sounds.append(Marshalls.raw_to_base64(ogg))
	return sounds
