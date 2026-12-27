"""Lower System V x86-64 instructions to Wasm. iced-x86 is build-time only."""

import subprocess

from iced_x86 import (ConditionCode as CC, Decoder, FlowControl as Flow, MemorySizeExt,
                      Mnemonic as M, OpKind as Kind, Register as R, RegisterExt as Reg,
                      RflagsBits as Flag)

from lift import PAGE, imports, relocations, section


ALIGN = 1
LOCALS = '(local $a i64) (local $b i64) (local $r i64)'
ZERO = '(v128.const i64x2 0 0)'
LOAD = {1: 'i64.load8_u', 2: 'i64.load16_u', 4: 'i64.load32_u', 8: 'i64.load', 16: 'v128.load'}
STORE = {1: 'i64.store8', 2: 'i64.store16', 4: 'i64.store32', 8: 'i64.store', 16: 'v128.store'}
ALU = {M.ADD: 'add', M.ADC: 'add', M.SUB: 'sub', M.SBB: 'sub', M.CMP: 'sub', M.NEG: 'sub',
       M.AND: 'and', M.TEST: 'and', M.OR: 'or', M.XOR: 'xor', M.IMUL: 'mul',
       M.SHL: 'shl', M.SHR: 'shr_u', M.SAR: 'shr_s', M.INC: 'add', M.DEC: 'sub'}
VECTORS = {M.PXOR: 'v128.xor', M.XORPS: 'v128.xor', M.PAND: 'v128.and', M.ANDPS: 'v128.and',
           M.XORPD: 'v128.xor', M.ANDPD: 'v128.and', M.ORPD: 'v128.or', M.PADDW: 'i16x8.add',
           M.ADDPS: 'f32x4.add', M.MULPS: 'f32x4.mul', M.SUBPS: 'f32x4.sub', M.DIVPS: 'f32x4.div',
           M.ADDPD: 'f64x2.add', M.MULPD: 'f64x2.mul', M.SUBPD: 'f64x2.sub', M.DIVPD: 'f64x2.div',
           M.POR: 'v128.or', M.ORPS: 'v128.or', M.PADDD: 'i32x4.add', M.PADDQ: 'i64x2.add',
           M.PSUBW: 'i16x8.sub', M.PSUBQ: 'i64x2.sub', M.PMULLW: 'i16x8.mul', M.PCMPGTB: 'i8x16.gt_s',
           M.PSUBB: 'i8x16.sub', M.PCMPEQB: 'i8x16.eq', M.PCMPEQW: 'i16x8.eq', M.PMINUB: 'i8x16.min_u',
           M.PMINUD: 'i32x4.min_u', M.PMINSD: 'i32x4.min_s', M.PMAXUD: 'i32x4.max_u', M.PMAXSD: 'i32x4.max_s',
           M.PADDB: 'i8x16.add', M.PSUBD: 'i32x4.sub', M.PCMPGTD: 'i32x4.gt_s', M.PCMPGTQ: 'i64x2.gt_s',
           M.PCMPGTW: 'i16x8.gt_s', M.PCMPEQD: 'i32x4.eq', M.PACKUSWB: 'i8x16.narrow_i16x8_u',
           M.PACKSSDW: 'i16x8.narrow_i32x4_s', M.PACKSSWB: 'i8x16.narrow_i16x8_s'}
UNPACK = {M.PUNPCKLBW: 1, M.PUNPCKLWD: 2, M.PUNPCKLDQ: 4, M.PUNPCKLQDQ: 8,
          M.UNPCKLPS: 4, M.UNPCKHPS: -4, M.UNPCKLPD: 8, M.UNPCKHPD: -8,
          M.PUNPCKHBW: -1, M.PUNPCKHWD: -2, M.PUNPCKHDQ: -4, M.PUNPCKHQDQ: -8}
SHIFTS = {M.PSRAD: 'i32x4.shr_s', M.PSRAW: 'i16x8.shr_s', M.PSRLQ: 'i64x2.shr_u', M.PSRLW: 'i16x8.shr_u',
          M.PSRLD: 'i32x4.shr_u', M.PSLLQ: 'i64x2.shl', M.PSLLD: 'i32x4.shl', M.PSLLW: 'i16x8.shl'}
FLOAT = {M.ADDSS: 'f32.add', M.MULSS: 'f32.mul', M.SUBSS: 'f32.sub', M.DIVSS: 'f32.div',
         M.ADDSD: 'f64.add', M.MULSD: 'f64.mul', M.SUBSD: 'f64.sub', M.DIVSD: 'f64.div'}

# System V assigns integer/pointer and floating arguments independently.
# Describe the subset used at the engine boundary. Pointers are still
# native addresses; they fit exactly in the host's 53-bit number range.
TYPES = {'i': 'i32', 'p': 'f64', 'f': 'f32', 'd': 'f64'}
ARGUMENTS = {
    'playSound': 'pf',
    'alSourcef': 'iif', 'alSourcePlay': 'i', 'alSourceStop': 'i', 'alSourceRewind': 'i',
    'sin': 'd', 'cos': 'd', 'acos': 'd', 'asin': 'd', 'atan2': 'dd', 'pow': 'dd', 'fmod': 'dd',
    'sinf': 'f', 'cosf': 'f', 'logf': 'f', 'sqrtf': 'f', 'fmodf': 'ff',
    'sincos': 'dpp', 'sincosf': 'fpp',
    'glClear': 'i', 'glClearColor': 'ffff', 'glViewport': 'iiii', 'glEnable': 'i', 'glDisable': 'i',
    'glCullFace': 'i', 'glFrontFace': 'i', 'glDepthMask': 'i', 'glDepthFunc': 'i', 'glBlendFunc': 'ii',
    'glAlphaFunc': 'if', 'glPolygonOffset': 'ff', 'glColorMask': 'iiii', 'glColor4ub': 'iiii',
    'glColor4f': 'ffff', 'glLightfv': 'iip', 'glMaterialfv': 'iip', 'glLightModelfv': 'ip',
    'glClipPlane': 'ip', 'glTexGeni': 'iii', 'glDeleteTextures': 'ip',
    'glMatrixMode': 'i', 'glLoadIdentity': '', 'glLoadMatrixf': 'p', 'glMultMatrixf': 'p',
    'glOrtho': 'dddddd', 'glPushMatrix': '', 'glPopMatrix': '', 'glTranslatef': 'fff',
    'glRotatef': 'ffff', 'glScalef': 'fff', 'glPointSize': 'f', 'glPointParameterfvARB': 'ip',
    'glPointParameterfARB': 'if', 'glBindTexture': 'ii', 'glTexEnvi': 'iii', 'glTexParameteri': 'iii',
    'glGenTextures': 'ip', 'glTexImage2D': 'iiiiiiiip',
    'glActiveTextureARB': 'i', 'glClientActiveTextureARB': 'i', 'glBindBufferARB': 'ii',
    'glBufferSubDataARB': 'ippp', 'glBufferDataARB': 'ippi', 'glEnableClientState': 'i',
    'glDisableClientState': 'i', 'glVertexPointer': 'iiip', 'glTexCoordPointer': 'iiip',
    'glNormalPointer': 'iip', 'glColorPointer': 'iiip', 'glDrawElements': 'iiip', 'glDrawArrays': 'iii',
    'glDepthRange': 'dd', 'glUseProgram': 'i', 'glActiveTexture': 'i',
    'glBindBuffer': 'ii', 'glBufferSubData': 'ippp', 'glVertexAttribPointer': 'iiiiip',
    'glEnableVertexAttribArray': 'i', 'glDisableVertexAttribArray': 'i',
    'glVertexAttrib4f': 'iffff', 'glVertexAttrib4fv': 'ip',
    'glUniform1i': 'ii', 'glUniform4fv': 'iip', 'glUniformMatrix3fv': 'iiip', 'glUniformMatrix4fv': 'iiip',
}
DOUBLES = {'sin', 'cos', 'acos', 'asin', 'atan2', 'pow', 'fmod'}
SINGLES = {'sinf', 'cosf', 'logf', 'sqrtf', 'fmodf'}


def abi(name):
    if name not in ARGUMENTS:
        # The first variadic double lives in xmm0 even when all integer
        # argument registers are already occupied by the printf header.
        extra = {'__snprintf_chk': ' f64', '__sprintf_chk': ' i64 i64 f64'}.get(name, '')
        return 'lib', f'(param i64 i64 i64 i64 i64 i64 i64{extra}) (result i64)'
    params = ' '.join(TYPES[kind] for kind in ARGUMENTS[name])
    result = ' (result f64)' if name in DOUBLES else ' (result f32)' if name in SINGLES else ''
    return 'api', f'(param {params}){result}'


def decode(binary, ranges=None):
    text = subprocess.check_output(['objdump', '-d', '-j', '.plt', '-j', '.plt.got', binary], text=True)
    if 'file format elf64-x86-64' not in text:
        raise ValueError('Expected an x86-64 executable')
    relative = relocations(binary)
    start, data = section(binary, '.text')
    code, exits, references, calls = {}, {}, {}, set()
    chunks = [Decoder(64, data, ip=start)] if ranges is None else (
        Decoder(64, data[a-start:b-start], ip=a) for a, b in ranges if start <= a < b <= start + len(data))
    for i in (insn for chunk in chunks for insn in chunk):
        pc = i.ip
        code[pc] = i
        if i.flow_control != Flow.NEXT:
            exits[pc] = [i.near_branch_target] if i.op0_kind == Kind.NEAR_BRANCH64 else []
            if i.flow_control == Flow.CALL and exits[pc]:
                calls.add(pc)
            if i.flow_control in (Flow.CALL, Flow.INDIRECT_CALL, Flow.CONDITIONAL_BRANCH):
                exits[pc].append(i.next_ip)
        if i.is_ip_rel_memory_operand:
            addr = i.ip_rel_memory_address
            references[pc] = addr if i.mnemonic == M.LEA else relative.get(addr, 0)
    return code, start + len(data), imports(text), exits, references, calls


def live_flags(program):
    # Most arithmetic flags are overwritten before anyone reads them. Work
    # backwards through the graph, including loops and split comparison blocks.
    live, writes = {}, {}
    changed = True
    while changed:
        changed = False
        for entry in reversed(program.blocks):
            needed = 0
            for target in program.edges[entry]:
                needed |= live.get(target, 0)
            for pc in reversed(program.blocks[entry]):
                i = program.code[pc]
                if i.flow_control == Flow.INDIRECT_BRANCH:
                    needed |= Flag.ZF | Flag.CF | Flag.OF | Flag.SF
                writes[pc] = needed & i.rflags_modified
                needed = i.rflags_read | (needed & ~i.rflags_modified)
            if needed != live.get(entry, 0):
                live[entry] = needed
                changed = True
    return writes


def prelude(program, used, sparse=None):
    program.flags = live_flags(program)
    # present.S stores the return address and caller's RSP in slots 1, 2.
    # XMM registers and flags are volatile across the SDL call. They do
    # not need to be serialized when saving a moment offline.
    for i in range(16):
        init = program.regs[2] if i == 4 else program.regs[i] if i in (3, 5, 12, 13, 14, 15) else 0
        yield f'(global $r{i} (export "r{i}") (mut i64) (i64.const {init}))'
        yield f'(global $v{i} (mut v128) {ZERO})'
    yield f'(global $fs (export "fs") (mut i64) (i64.const {program.regs[16]}))'
    for name in 'czsop':
        yield f'(global ${name} (mut i32) (i32.const 0))'
    program.fmod = next((p for p in used if program.imports[p] in ('fmod', 'fmodf')), None)
    if program.fmod or sparse:
        yield '(global $st0 (mut f64) (f64.const 0)) (global $st1 (mut f64) (f64.const 0))'

    # divq divides RDX:RAX. The quotient fits iff the divisor exceeds
    # RDX. Shift the low word into the remainder one bit at a time,
    # remembering the carry before the 65th bit is lost.
    yield '''(func $divq (param $d i64) (local $q i64) (local $r i64) (local $n i32) (local $carry i32)
        (local.set $q (global.get $r0)) (local.set $r (global.get $r2))
        (if (i64.eqz (local.get $r)) (then
          (global.set $r0 (i64.div_u (local.get $q) (local.get $d)))
          (global.set $r2 (i64.rem_u (local.get $q) (local.get $d))) (return)))
        (if (i64.ge_u (local.get $r) (local.get $d)) (then unreachable))
        (local.set $n (i32.const 64))
        (loop
          (local.set $carry (i64.lt_s (local.get $r) (i64.const 0)))
          (local.set $r (i64.or (i64.shl (local.get $r) (i64.const 1)) (i64.shr_u (local.get $q) (i64.const 63))))
          (local.set $q (i64.shl (local.get $q) (i64.const 1)))
          (if (i32.or (local.get $carry) (i64.ge_u (local.get $r) (local.get $d))) (then
            (local.set $r (i64.sub (local.get $r) (local.get $d)))
            (local.set $q (i64.or (local.get $q) (i64.const 1)))))
          (br_if 0 (local.tee $n (i32.sub (local.get $n) (i32.const 1)))))
        (global.set $r0 (local.get $q)) (global.set $r2 (local.get $r)))'''
    if sparse:
        # Match the Intel bin midpoint and integer rounding used by the
        # tracer in sparse.reciprocal, including flush-to-zero and NaNs.
        yield '''(func $rcp (param $x i32) (result i32) (local $sign i32) (local $exp i32) (local $d i32)
            (local.set $sign (i32.and (local.get $x) (i32.const 0x80000000)))
            (local.set $exp (i32.and (i32.shr_u (local.get $x) (i32.const 23)) (i32.const 255)))
            (if (i32.eqz (local.get $exp)) (then (return (i32.or (local.get $sign) (i32.const 0x7f800000)))))
            (if (i32.gt_u (i32.xor (local.get $x) (local.get $sign)) (i32.const 0x7f800000))
              (then (return (i32.or (local.get $x) (i32.const 0x400000)))))
            (if (i32.ge_u (local.get $exp) (i32.const 253)) (then (return (local.get $sign))))
            (local.set $d (i32.or (i32.const 4097) (i32.and (i32.shr_u (local.get $x) (i32.const 11)) (i32.const 4094))))
            (i32.or (local.get $sign) (i32.add
              (i32.shl (i32.sub (i32.const 252) (local.get $exp)) (i32.const 23))
              (i32.shl (i32.div_u (i32.add (i32.const 33554432) (i32.shr_u (local.get $d) (i32.const 1)))
                (local.get $d)) (i32.const 11)))))'''
        # Truncating x/y and multiplying back can round away the remainder.
        # Reduce by binary multiples of the divisor, then restore the sign.
        yield '''(func $remainder (param $x f64) (param $y f64) (result f64) (local $r f64) (local $d f64)
            (local.set $r (f64.abs (local.get $x)))
            (local.set $y (f64.abs (local.get $y)))
            (if (i32.or (f64.eq (local.get $r) (f64.const inf)) (f64.eq (local.get $y) (f64.const 0)))
              (then (return (f64.const nan))))
            (if (i32.eqz (f64.ge (local.get $r) (local.get $y)))
              (then (return (select (local.get $x) (f64.const nan) (f64.lt (local.get $r) (local.get $y))))))
            (local.set $d (local.get $y))
            (block (loop
              (br_if 1 (f64.gt (f64.add (local.get $d) (local.get $d)) (local.get $r)))
              (local.set $d (f64.add (local.get $d) (local.get $d))) (br 0)))
            (block (loop
              (if (f64.ge (local.get $r) (local.get $d))
                (then (local.set $r (f64.sub (local.get $r) (local.get $d)))))
              (br_if 1 (f64.eq (local.get $d) (local.get $y)))
              (local.set $d (f64.mul (local.get $d) (f64.const 0.5))) (br 0)))
            (f64.copysign (local.get $r) (local.get $x)))'''
        # Sparse cuts have no arithmetic imports. Accumulate the two cross
        # products separately so each 32-bit carry fits alongside a product.
        yield '''(func $high (param $a i64) (param $b i64) (result i64)
            (local $al i64) (local $ah i64) (local $bl i64) (local $bh i64) (local $cross i64)
            (local.set $al (i64.and (local.get $a) (i64.const 4294967295)))
            (local.set $ah (i64.shr_u (local.get $a) (i64.const 32)))
            (local.set $bl (i64.and (local.get $b) (i64.const 4294967295)))
            (local.set $bh (i64.shr_u (local.get $b) (i64.const 32)))
            (local.set $cross (i64.add (i64.mul (local.get $ah) (local.get $bl))
              (i64.shr_u (i64.mul (local.get $al) (local.get $bl)) (i64.const 32))))
            (i64.add (i64.mul (local.get $ah) (local.get $bh))
              (i64.add (i64.shr_u (local.get $cross) (i64.const 32))
                (i64.shr_u (i64.add (i64.mul (local.get $al) (local.get $bh))
                  (i64.and (local.get $cross) (i64.const 4294967295))) (i64.const 32)))))'''
    yield from sparse or address_space(program)
    yield '''(func $push (param $x i64)
        (global.set $r4 (i64.sub (global.get $r4) (i64.const 8)))
        (i64.store (call $ptr (global.get $r4) (i32.const 4088)) (local.get $x)))
      (func $pop (result i64)
        (i64.load (call $ptr (global.get $r4) (i32.const 4088)))
        (global.set $r4 (i64.add (global.get $r4) (i64.const 8))))'''
    yield from host_calls(program, used)


def address_space(program):
    # Compare the full pointer before narrowing it. Emit a few affine
    # windows (usually mappings, heap, stack), largest first for hot loads.
    yield '(func $project (export "project") (param $p i64) (result i32)'
    for lo, hi, dst in sorted(program.regions, key=lambda r: r[0] - r[1]):
        yield f'''(if (i64.lt_u (i64.sub (local.get $p) (i64.const {lo})) (i64.const {hi-lo}))
          (then (return (i32.add (i32.wrap_i64 (local.get $p)) (i32.const {(dst-lo) & 0xffffffff})))))'''
    extensions = '\n'.join(
        f'(if (i64.eq (local.get $p) (i64.const {addr})) (then '
        f'(global.set $pc (i32.const {(program.base + slot) & 0xffffffff})) return))'
        for slot, addr in program.external.items())
    yield f'''(if (i64.ge_u (local.get $p) (i64.const {program.regions[0][2]})) (then unreachable))
        (i32.wrap_i64 (local.get $p)))
      (func $ptr (param $p i64) (param $limit i32) (result i32)
        (call $addr (call $project (local.get $p)) (local.get $limit)))
      (func $jump (param $p i64)
        (if (i64.ge_u (i64.sub (local.get $p) (i64.const {program.base + program.start}))
                      (i64.const {program.end - program.start})) (then {extensions} unreachable))
        (global.set $pc (i32.wrap_i64 (local.get $p))))'''


def host_calls(program, used):
    # Integer arguments: RDI, RSI, RDX, RCX, R8, R9, then the stack.
    params = [f'(global.get $r{i})' for i in (7, 6, 2, 1, 8, 9)]
    stack = [f'(i64.load (call $ptr (i64.add (global.get $r4) (i64.const {offset})) (i32.const 4088)))'
             for offset in (0, 8, 16)]
    for target in used:
        yield f'(func $b{target} (call $jump (call $pop))'
        name = program.imports[target]
        if name in ARGUMENTS:
            integer, vector = iter(params + stack), iter(range(8))
            args = []
            for kind in ARGUMENTS[name]:
                if kind in 'ip':
                    op = 'i32.wrap_i64' if kind == 'i' else 'f64.convert_i64_u'
                    args.append(f'({op} {next(integer)})')
                else:
                    lane = 'f32x4' if kind == 'f' else 'f64x2'
                    args.append(f'({lane}.extract_lane 0 (global.get $v{next(vector)}))')
            call = f'(call $api{target} {" ".join(args)})'
            if name in DOUBLES:
                call = f'(global.set $v0 (f64x2.replace_lane 0 {ZERO} {call}))'
            elif name in SINGLES:
                call = f'(global.set $v0 (f32x4.replace_lane 0 {ZERO} {call}))'
            yield f'{call} (return_call $run)'
        elif name not in ('SDL_RenderPresent', 'SDL_GL_SwapWindow'):
            extra = '(i64.const 0)'
            if name in ('__snprintf_chk', '__sprintf_chk'):
                extra = ' '.join(stack if name == '__sprintf_chk' else stack[:1]) + ' (f64x2.extract_lane 0 (global.get $v0))'
            yield f'(global.set $r0 (call $api{target} {" ".join(params)} {extra}))'
            if name == 'pthread_mutex_lock':
                # A busy lock yields at the caller's return PC. The scheduler
                # transfers ownership before resuming it with success.
                yield '(if (i64.eqz (global.get $r0)) (then (return_call $run))) (global.set $r0 (i64.const 0))'
            elif name not in ('pthread_barrier_wait', 'pthread_cond_wait'):
                yield '(return_call $run)'
        yield ')'


def narrow(size, value):
    if size == 8:
        return value
    if size == 4:
        return f'(i64.extend_i32_u (i32.wrap_i64 {value}))'
    return f'(i64.and {value} (i64.const {(1 << (8 * size)) - 1}))'


def signed(size, value):
    return value if size == 8 else f'(i64.extend{size * 8}_s {value})'


def reg(r):
    if Reg.is_xmm(r):
        return f'(global.get $v{Reg.number(r)})'
    if not Reg.is_gpr(r):
        raise NotImplementedError
    value = f'(global.get $r{Reg.number(Reg.full_register(r))})'
    if R.AH <= r <= R.BH:
        value = f'(i64.shr_u {value} (i64.const 8))'
    return narrow(Reg.size(r), value)


def put(r, value):
    if Reg.is_xmm(r):
        return f'(global.set $v{Reg.number(r)} {value})'
    if not Reg.is_gpr(r):
        raise NotImplementedError
    full, size = Reg.full_register(r), Reg.size(r)
    # 32-bit writes clear the high half. Smaller writes preserve all other bits.
    value = narrow(size, value)
    if size < 4:
        mask = (1 << (8 * size)) - 1
        if R.AH <= r <= R.BH:
            value, mask = f'(i64.shl {value} (i64.const 8))', mask << 8
        value = f'(i64.or (i64.and {reg(full)} (i64.const {~mask})) {value})'
    return f'(global.set $r{Reg.number(full)} {value})'


def address(p, i):
    if i.is_ip_rel_memory_operand:
        return f'(i64.const {p.base + i.ip_rel_memory_address})'
    disp = i.memory_displacement
    terms = []
    if i.memory_segment == R.FS:
        terms.append('(global.get $fs)')
    elif i.memory_segment == R.GS:
        raise NotImplementedError
    if i.memory_base:
        terms.append(reg(i.memory_base))
    if i.memory_index:
        index = reg(i.memory_index)
        if i.memory_index_scale != 1:
            index = f'(i64.mul {index} (i64.const {i.memory_index_scale}))'
        terms.append(index)
    if disp or not terms:
        terms.append(f'(i64.const {disp})')
    result = terms[0]
    for term in terms[1:]:
        result = f'(i64.add {result} {term})'
    return result


def width(i, n):
    return Reg.size(i.op_register(n)) if i.op_kind(n) == Kind.REGISTER else MemorySizeExt.size(i.memory_size)


def operand(p, i, n):
    kind = i.op_kind(n)
    if kind == Kind.REGISTER:
        return reg(i.op_register(n))
    if kind == Kind.MEMORY:
        size = width(i, n)
        return f'({LOAD[size]} (call $ptr {address(p, i)} (i32.const {PAGE - size})))'
    if Kind.IMMEDIATE8 <= kind <= Kind.IMMEDIATE32TO64:
        return f'(i64.const {i.immediate(n)})'
    raise NotImplementedError


def write(p, i, value):
    if i.op0_kind == Kind.REGISTER:
        return put(i.op0_register, value)
    size = width(i, 0)
    return f'({STORE[size]} (call $ptr {address(p, i)} (i32.const {PAGE - size})) {value})'


def condition(code):
    # Each adjacent pair is a condition and its inverse.
    test = {CC.O: '(global.get $o)', CC.B: '(global.get $c)', CC.E: '(global.get $z)',
            CC.BE: '(i32.or (global.get $c) (global.get $z))', CC.S: '(global.get $s)',
            CC.P: '(global.get $p)',
            CC.L: '(i32.xor (global.get $s) (global.get $o))',
            CC.LE: '(i32.or (global.get $z) (i32.xor (global.get $s) (global.get $o)))'}
    positive = code if code % 2 else code - 1
    if positive not in test:
        raise NotImplementedError
    return test[code] if code == positive else f'(i32.eqz {test[positive]})'


def arithmetic(p, i):
    op, size, flags = i.mnemonic, width(i, 0), p.flags[i.ip]
    if op == M.CMPXCHG:
        ax = {1: R.AL, 2: R.AX, 4: R.EAX, 8: R.RAX}[size]
        left, right = reg(ax), operand(p, i, 0)
        op, flags = M.CMP, flags | Flag.ZF
    elif op == M.NEG:
        left, right = '(i64.const 0)', operand(p, i, 0)
    elif op in (M.INC, M.DEC):
        left, right = operand(p, i, 0), '(i64.const 1)'
    else:
        left, right = (operand(p, i, k) for k in (i.op_count - 2, i.op_count - 1))
    shift = op in (M.SHL, M.SAR, M.SHR)
    if shift:
        right = f'(i64.and {right} (i64.const {63 if size == 8 else 31}))'
        if op == M.SAR:
            left = signed(size, left)
    if flags:
        left, right = narrow(size, left) if op != M.SAR else left, narrow(size, right)
        code = [f'(local.set $a {left})', f'(local.set $b {right})']
        left, right = '(local.get $a)', '(local.get $b)'
    else:
        code = []
    result = f'(i64.{ALU[op]} {left} {right})'
    if op in (M.ADC, M.SBB):
        result = f'(i64.{ALU[op]} {result} (i64.extend_i32_u (global.get $c)))'
    if flags:
        code.append(f'(local.set $r {narrow(size, result)})')
        result = '(local.get $r)'
        if shift:
            code.append('(if (i64.ne (local.get $b) (i64.const 0)) (then')
        if flags & Flag.ZF:
            code.append('(global.set $z (i64.eqz (local.get $r)))')
        if flags & Flag.PF:
            code.append('(global.set $p (i32.eqz (i32.and (i32.const 1) (i32.popcnt '
                        '(i32.and (i32.const 255) (i32.wrap_i64 (local.get $r)))))))')
        if flags & Flag.SF:
            code.append(f'(global.set $s (i64.lt_s {signed(size, result)} (i64.const 0)))')
        if flags & (Flag.CF | Flag.OF):
            carry = overflow = '(i32.const 0)'
            if op == M.IMUL:
                # A signed product fits if dividing the truncated result by
                # a nonzero factor recovers the other. Avoid MIN / -1 in Wasm.
                if size == 8:
                    overflow = f'''(if (result i32) (i64.eqz {right}) (then (i32.const 0))
                      (else (if (result i32) (i64.eq {right} (i64.const -1))
                        (then (i64.eq {left} (i64.const -9223372036854775808)))
                        (else (i64.ne (i64.div_s {result} {right}) {left})))))'''
                else:
                    full = f'(i64.mul {signed(size, left)} {signed(size, right)})'
                    overflow = f'(i64.ne {full} {signed(size, result)})'
                carry = overflow
            if op in (M.SHR, M.SAR):
                bit = f'(i64.sub {right} (i64.const 1))'
                carry = f'(i32.and (i32.wrap_i64 (i64.shr_u {left} {bit})) (i32.const 1))'
                if op == M.SHR:
                    overflow = f'(i64.lt_s {signed(size, left)} (i64.const 0))'
            if op == M.SHL:
                bit = f'(i64.sub (i64.const {size*8}) {right})'
                carry = f'(i32.and (i32.wrap_i64 (i64.shr_u {left} {bit})) (i32.const 1))'
                overflow = f'(i32.xor {carry} (i64.lt_s {signed(size, result)} (i64.const 0)))'
            if ALU[op] in ('add', 'sub'):
                sub = ALU[op] == 'sub'
                x, y = (left, right) if sub else (result, left)
                carry = f'(i64.lt_u {x} {y})'
                if op in (M.ADC, M.SBB):
                    carry = f'(i32.or {carry} (i32.and (global.get $c) (i64.eq {x} {y})))'
                signs = f'(i64.xor {left} {right})'
                if not sub:
                    signs = f'(i64.xor {signs} (i64.const -1))'
                bits = f'(i64.and {signs} (i64.xor {left} {result}))'
                overflow = f'(i64.lt_s {signed(size, bits)} (i64.const 0))'
            if flags & Flag.CF:
                code.append(f'(global.set $c {carry})')
            if flags & Flag.OF:
                code.append(f'(global.set $o {overflow})')
        if shift:
            code.append('))')
    if i.mnemonic == M.CMPXCHG:
        code.append(f'''(if (global.get $z) (then {write(p, i, operand(p, i, 1))})
                         (else {put(ax, '(local.get $b)')}))''')
    elif op not in (M.CMP, M.TEST):
        code.append(write(p, i, result))
    elif not flags:
        code.append(f'(drop {result})')
    return ' '.join(code)


def divide(p, i):
    size, sign = width(i, 0), i.mnemonic == M.IDIV
    kind = 's' if sign else 'u'
    divisor = operand(p, i, 0)
    if sign:
        divisor = signed(size, divisor)
    if size == 2:
        dividend = f'(i64.or (i64.shl {reg(R.DX)} (i64.const 16)) {reg(R.AX)})'
        if sign:
            dividend = signed(4, dividend)
        check = ''
    elif size == 4:
        dividend = f'(i64.or (i64.shl {reg(R.RDX)} (i64.const 32)) {reg(R.EAX)})'
        check = ''
    elif size == 8:
        if not sign:
            return f'(call $divq {divisor})'
        dividend = reg(R.RAX)
        high = f'(i64.shr_s {dividend} (i64.const 63))'
        # A genuine double-width dividend cannot be narrowed safely.
        check = f'(if (i64.ne {reg(R.RDX)} {high}) (then unreachable))'
    else:
        raise NotImplementedError
    ax, dx = {2: (R.AX, R.DX), 4: (R.EAX, R.EDX), 8: (R.RAX, R.RDX)}[size]
    quotient = '(local.get $r)'
    extended = (signed if sign else narrow)(size, quotient)
    return f'''{check} (local.set $a {dividend}) (local.set $b {divisor})
        (local.set $r (i64.div_{kind} (local.get $a) (local.get $b)))
        (if (i64.ne {quotient} {extended}) (then unreachable))
        {put(ax, quotient)} {put(dx, f'(i64.rem_{kind} (local.get $a) (local.get $b))')}'''


def shuffle(a, b, indices):
    return f'(i8x16.shuffle {" ".join(map(str, indices))} {a} {b})'


def mask_dwords(value, keep):
    if keep & 15 == 15:
        return value
    mask = ' '.join('-1' if keep & (1 << n) else '0' for n in range(4))
    return f'(v128.and {value} (v128.const i32x4 {mask}))'


def vector(p, i):
    op = i.mnemonic
    b = operand(p, i, 1)
    # Cache policy is invisible to the cooperative guest. Streaming
    # stores still write all 16 bytes through the normal address guards.
    if op in (M.MOVAPS, M.MOVUPS, M.MOVDQA, M.MOVDQU, M.MOVAPD, M.MOVUPD, M.MOVNTPS, M.MOVNTDQ):
        return write(p, i, b)
    if op in (M.MOVLPS, M.MOVLPD, M.MOVHPS, M.MOVHPD):
        lane = int(op in (M.MOVHPS, M.MOVHPD))
        if i.op0_kind == Kind.MEMORY:
            return write(p, i, f'(i64x2.extract_lane {lane} {b})')
        return write(p, i, f'(i64x2.replace_lane {lane} {reg(i.op0_register)} {b})')
    if op in (M.MOVD, M.MOVQ, M.MOVSS, M.MOVSD):
        size = 4 if op in (M.MOVD, M.MOVSS) else 8
        src, dst = Reg.is_xmm(i.op1_register), Reg.is_xmm(i.op0_register)
        if src:
            b = f'(i64x2.extract_lane 0 {b})'
        if dst:
            old = reg(i.op0_register) if src and op in (M.MOVSS, M.MOVSD) else ZERO
            b = f'(i32x4.replace_lane 0 {old} (i32.wrap_i64 {b}))' if size == 4 else f'(i64x2.replace_lane 0 {old} {b})'
        return write(p, i, b)
    if op == M.PEXTRW:
        return write(p, i, f'(i64.extend_i32_u (i16x8.extract_lane_u {i.immediate8 & 7} {b}))')
    if op in (M.PEXTRD, M.EXTRACTPS):
        return write(p, i, f'(i64.extend_i32_u (i32x4.extract_lane {i.immediate8 & 3} {b}))')
    if op == M.PEXTRQ:
        return write(p, i, f'(i64x2.extract_lane {i.immediate8 & 1} {b})')
    if op == M.PINSRW:
        return write(p, i, f'(i16x8.replace_lane {i.immediate8 & 7} {reg(i.op0_register)} (i32.wrap_i64 {b}))')
    if op == M.PINSRD:
        return write(p, i, f'(i32x4.replace_lane {i.immediate8 & 3} {reg(i.op0_register)} (i32.wrap_i64 {b}))')
    if op == M.PINSRQ:
        return write(p, i, f'(i64x2.replace_lane {i.immediate8 & 1} {reg(i.op0_register)} {b})')
    if op in (M.CVTTSS2SI, M.CVTTSD2SI):
        t = 'f32' if op == M.CVTTSS2SI else 'f64'
        b = scalar(i, b, t)
        bits = 8 * width(i, 0)
        limit = 1 << (bits - 1)
        # Masked invalid conversions return the destination's sign bit, not a trap.
        value = f'(select (i{bits}.trunc_sat_{t}_s {b}) (i{bits}.const {-limit}) ({t}.lt {b} ({t}.const {limit})))'
        return write(p, i, f'(i64.extend_i32_u {value})' if bits == 32 else value)
    if op in (M.MOVMSKPS, M.MOVMSKPD, M.PMOVMSKB):
        lanes = {M.MOVMSKPS: 'i32x4', M.MOVMSKPD: 'i64x2', M.PMOVMSKB: 'i8x16'}[op]
        return write(p, i, f'(i64.extend_i32_u ({lanes}.bitmask {b}))')
    a = reg(i.op0_register)
    if op in VECTORS:
        result = f'({VECTORS[op]} {a} {b})'
    elif op == M.PTEST:
        return f'''(global.set $z (i32.eqz (v128.any_true (v128.and {a} {b}))))
            (global.set $c (i32.eqz (v128.any_true (v128.andnot {b} {a}))))
            (global.set $p (i32.const 0)) (global.set $s (i32.const 0)) (global.set $o (i32.const 0))'''
    elif op == M.INSERTPS:
        src = f'(i32.wrap_i64 {b})' if i.op1_kind == Kind.MEMORY else f'(i32x4.extract_lane {i.immediate8 >> 6} {b})'
        result = mask_dwords(f'(i32x4.replace_lane {(i.immediate8 >> 4) & 3} {a} {src})', ~i.immediate8)
    elif op in (M.PBLENDW, M.BLENDPS):
        size = 2 if op == M.PBLENDW else 4
        result = shuffle(a, b, (n + 16 if i.immediate8 & (1 << (n // size)) else n for n in range(16)))
    elif op in (M.BLENDVPS, M.BLENDVPD, M.PBLENDVB):
        lanes = {M.BLENDVPS: 'i32x4', M.BLENDVPD: 'i64x2', M.PBLENDVB: 'i8x16'}[op]
        result = f'(v128.bitselect {b} {a} ({lanes}.lt_s {reg(R.XMM0)} {ZERO}))'
    elif op == M.ADDSUBPS:
        result = shuffle(f'(f32x4.sub {a} {b})', f'(f32x4.add {a} {b})',
                         (n + 16 if n & 4 else n for n in range(16)))
    elif op == M.DPPS:
        # Multiply once before reducing, using the destination for the products.
        # Disabled inputs contribute +0; the two pair sums round separately.
        products = write(p, i, f'(f32x4.mul {a} {b})')
        x, y, z, w = (f'(f32x4.extract_lane {n} {a})' if i.immediate8 & (16 << n) else '(f32.const 0)'
                      for n in range(4))
        total = f'(f32.add (f32.add {x} {y}) (f32.add {z} {w}))'
        result = mask_dwords(f'(f32x4.splat {total})', i.immediate8)
        return f'{products} {write(p, i, result)}'
    elif op == M.CMPPS:
        pred = i.immediate8 & 7
        if pred in (3, 7):
            result = f'(v128.or (f32x4.ne {a} {a}) (f32x4.ne {b} {b}))'
        else:
            result = f'(f32x4.{("eq", "lt", "le")[pred & 3]} {a} {b})'
        if pred >= 4:
            result = f'(v128.not {result})'
    elif op in (M.MINPS, M.MAXPS):
        # SSE takes the right operand for equal signed zeros and NaNs.
        cmp = 'lt' if op == M.MINPS else 'gt'
        result = f'(v128.bitselect {a} {b} (f32x4.{cmp} {a} {b}))'
    elif op == M.SQRTPD:
        result = f'(f64x2.sqrt {b})'
    elif op == M.ROUNDPD:
        result = round_sse(p, i, 'f64x2', b)
    elif op == M.RCPPS and hasattr(p, 'mxcsr') and i.op1_kind == Kind.REGISTER:
        result = ZERO
        for lane in range(4):
            result = f'(i32x4.replace_lane {lane} {result} (call $rcp (i32x4.extract_lane {lane} {b})))'
    elif op in (M.SQRTPS, M.RSQRTPS, M.RCPPS):
        result = b if op == M.RCPPS else f'(f32x4.sqrt {b})'
        if op != M.SQRTPS:
            result = f'(f32x4.div (f32x4.splat (f32.const 1)) {result})'
    elif op in (M.CVTPS2DQ, M.CVTTPS2DQ):
        # Wasm saturates negative overflow to INT_MIN already. Positive
        # overflow and NaNs also produce INT_MIN on x86, not INT_MAX or 0.
        rounded = f'(f32x4.nearest {b})' if op == M.CVTPS2DQ else b
        result = f'(v128.bitselect (i32x4.trunc_sat_f32x4_s {rounded}) (i32x4.splat (i32.const -2147483648)) (f32x4.lt {rounded} (f32x4.splat (f32.const 2147483648))))'
    elif op == M.CVTTPD2DQ:
        # Narrow the two double-width comparison masks alongside the
        # results. The unused upper half must be zero, even for NaNs.
        valid = f'(f64x2.lt {b} (f64x2.splat (f64.const 2147483648)))'
        mask = shuffle(valid, ZERO, [0, 1, 2, 3, 8, 9, 10, 11, *range(16, 24)])
        result = f'(v128.bitselect (i32x4.trunc_sat_f64x2_s_zero {b}) (v128.const i32x4 -2147483648 -2147483648 0 0) {mask})'
    elif op in (M.PANDN, M.ANDNPS, M.ANDNPD):
        result = f'(v128.andnot {b} {a})'
    elif op in (M.MOVLHPS, M.MOVHLPS):
        lane = int(op == M.MOVLHPS)
        result = f'(i64x2.replace_lane {lane} {a} (i64x2.extract_lane {1-lane} {b}))'
    elif op == M.CVTDQ2PS:
        result = f'(f32x4.convert_i32x4_s {b})'
    elif op == M.CVTPD2PS:
        result = f'(f32x4.demote_f64x2_zero {b})'
    elif op in (M.CVTPS2PD, M.CVTDQ2PD, M.PMOVZXWD, M.PMOVZXDQ, M.PMOVSXWQ):
        if i.op1_kind == Kind.MEMORY:
            b = f'(i64x2.replace_lane 0 {ZERO} {b})'
        if op == M.CVTPS2PD:
            result = f'(f64x2.promote_low_f32x4 {b})'
        elif op == M.CVTDQ2PD:
            result = f'(f64x2.convert_low_i32x4_s {b})'
        elif op == M.PMOVZXWD:
            result = f'(i32x4.extend_low_i16x8_u {b})'
        elif op == M.PMOVZXDQ:
            result = f'(i64x2.extend_low_i32x4_u {b})'
        else:
            result = f'(i64x2.extend_low_i32x4_s (i32x4.extend_low_i16x8_s {b}))'
    elif op in UNPACK:
        lane = abs(UNPACK[op])
        start = 0 if UNPACK[op] > 0 else 8
        result = shuffle(a, b, (j + k + x for j in range(start, start + 8, lane) for k in (0, 16) for x in range(lane)))
    elif op == M.PMULUDQ:
        # Multiply the low dword of each qword, not adjacent lanes.
        mask = '(v128.const i64x2 4294967295 4294967295)'
        result = f'(i64x2.mul (v128.and {a} {mask}) (v128.and {b} {mask}))'
    elif op == M.SHUFPD:
        lanes = [i.immediate8 & 1, 2 + ((i.immediate8 >> 1) & 1)]
        result = shuffle(a, b, (lane * 8 + k for lane in lanes for k in range(8)))
    elif op == M.MOVDDUP:
        if i.op1_kind == Kind.REGISTER:
            b = f'(i64x2.extract_lane 0 {b})'
        result = f'(i64x2.splat {b})'
    elif op in (M.MOVSLDUP, M.MOVSHDUP):
        lanes = (0, 0, 2, 2) if op == M.MOVSLDUP else (1, 1, 3, 3)
        result = shuffle(b, ZERO, (lane * 4 + k for lane in lanes for k in range(4)))
    elif op == M.PSHUFB:
        # Keep bit 7 so that Wasm swizzle zeroes those lanes, but ignore bits 4-6.
        result = f'(i8x16.swizzle {a} (v128.and {b} (i8x16.splat (i32.const 143))))'
    elif op == M.PALIGNR:
        count = i.immediate8
        if count <= 16:
            result = shuffle(b, a, range(count, count + 16))
        else:
            result = shuffle(a, ZERO, (min(16, count - 16 + n) for n in range(16)))
    elif op in (M.PSHUFD, M.SHUFPS):
        lanes = [(i.immediate8 >> (2 * n)) & 3 for n in range(4)]
        if op == M.SHUFPS:
            lanes[2:] = [lane + 4 for lane in lanes[2:]]
        else:
            a, b = b, ZERO
        result = shuffle(a, b, (lane * 4 + k for lane in lanes for k in range(4)))
    elif op == M.PSHUFLW:
        lanes = [(i.immediate8 >> (2 * n)) & 3 for n in range(4)] + [4, 5, 6, 7]
        result = shuffle(b, ZERO, (lane * 2 + k for lane in lanes for k in range(2)))
    elif op == M.PSRLDQ:
        result = shuffle(a, ZERO, (min(16, n + i.immediate8) for n in range(16)))
    elif op == M.PSLLDQ:
        result = shuffle(ZERO, a, (max(0, 16 + n - i.immediate8) for n in range(16)))
    elif op in SHIFTS and i.op1_kind == Kind.IMMEDIATE8:
        # SSE shifts bits off the end; Wasm masks counts to the lane width.
        lane = 64 if op in (M.PSLLQ, M.PSRLQ) else 16 if op in (M.PSLLW, M.PSRLW, M.PSRAW) else 32
        count = min(i.immediate8, lane-1) if op in (M.PSRAD, M.PSRAW) else i.immediate8
        result = ZERO if count >= lane else f'({SHIFTS[op]} {a} (i32.const {count}))'
    elif op in FLOAT or op in (M.CVTSI2SS, M.CVTSI2SD, M.CVTSS2SD, M.CVTSD2SS, M.COMISS, M.COMISD,
                              M.UCOMISS, M.UCOMISD, M.CMPSS, M.CMPSD, M.SQRTSS, M.SQRTSD,
                              M.MINSS, M.MAXSS, M.MINSD, M.MAXSD, M.ROUNDSS, M.ROUNDSD):
        t = 'f32' if op in (M.CVTSI2SS, M.CVTSD2SS, M.COMISS, M.UCOMISS, M.CMPSS,
                            M.SQRTSS, M.MINSS, M.MAXSS, M.ROUNDSS) else FLOAT[op][:3] if op in FLOAT else 'f64'
        lanes = 'f32x4' if t == 'f32' else 'f64x2'
        x = f'({lanes}.extract_lane 0 {a})'
        if op in (M.CVTSI2SS, M.CVTSI2SD):
            value = f'({t}.convert_i64_s {signed(width(i, 1), b)})'
        elif op == M.CVTSS2SD:
            value = f'(f64.promote_f32 {scalar(i, b, "f32")})'
        elif op == M.CVTSD2SS:
            value = f'(f32.demote_f64 {scalar(i, b, "f64")})'
        elif op in (M.COMISS, M.COMISD, M.UCOMISS, M.UCOMISD):
            y = scalar(i, b, t)
            return f'''(global.set $z (i32.eqz (i32.or ({t}.lt {x} {y}) ({t}.gt {x} {y}))))
                (global.set $p (i32.or ({t}.ne {x} {x}) ({t}.ne {y} {y})))
                (global.set $c (i32.eqz ({t}.ge {x} {y}))) (global.set $s (i32.const 0)) (global.set $o (i32.const 0))'''
        elif op in (M.CMPSS, M.CMPSD) and i.immediate8 in (0, 1, 2, 4, 5, 6):
            y = scalar(i, b, t)
            test = f'({t}.{("eq", "lt", "le")[i.immediate8 & 3]} {x} {y})'
            if i.immediate8 >= 4:
                test = f'(i32.eqz {test})'
            mask = f'(i32.sub (i32.const 0) {test})'
            if t == 'f32':
                return write(p, i, f'(i32x4.replace_lane 0 {a} {mask})')
            return write(p, i, f'(i64x2.replace_lane 0 {a} (i64.extend_i32_s {mask}))')
        elif op in (M.SQRTSS, M.SQRTSD):
            value = f'({t}.sqrt {scalar(i, b, t)})'
        elif op in (M.ROUNDSS, M.ROUNDSD):
            value = round_sse(p, i, t, scalar(i, b, t))
        elif op in (M.MINSS, M.MAXSS, M.MINSD, M.MAXSD):
            y = scalar(i, b, t)
            test = 'lt' if op in (M.MINSS, M.MINSD) else 'gt'
            value = f'(select {x} {y} ({t}.{test} {x} {y}))'
        elif op not in FLOAT:
            raise NotImplementedError
        else:
            value = f'({FLOAT[op]} {x} {scalar(i, b, t)})'
        result = f'({lanes}.replace_lane 0 {a} {value})'
    else:
        raise NotImplementedError
    return write(p, i, result)


def round_sse(p, i, t, y):
    modes = ('nearest', 'floor', 'ceil', 'trunc')
    # Bit 2 selects MXCSR instead of the immediate. Non-sparse programs
    # use the default round-to-nearest environment.
    mode = 0 if i.immediate8 & 4 else i.immediate8 & 3
    value = f'({t}.{modes[mode]} {y})'
    if i.immediate8 & 4 and hasattr(p, 'mxcsr'):
        result = 'v128' if t == 'f64x2' else t
        for rc in range(1, 4):
            test = f'(i64.eq (i64.and (global.get $mxcsr) (i64.const 24576)) (i64.const {rc << 13}))'
            value = f'(if (result {result}) {test} (then ({t}.{modes[rc]} {y})) (else {value}))'
    return value


def scalar(i, value, t):
    if Reg.is_xmm(i.op1_register):
        return f'(f32x4.extract_lane 0 {value})' if t == 'f32' else f'(f64x2.extract_lane 0 {value})'
    return f'(f32.reinterpret_i32 (i32.wrap_i64 {value}))' if t == 'f32' else f'(f64.reinterpret_i64 {value})'


def instruction(p, i):
    op = i.mnemonic
    if op in (M.NOP, M.PAUSE, M.ENDBR64, M.PREFETCHT0, M.PREFETCHT2, M.MFENCE, M.SFENCE, M.CLD):
        return ''
    if hasattr(p, 'mxcsr'):
        if op == M.STMXCSR:
            return write(p, i, '(global.get $mxcsr)')
        if op == M.LDMXCSR:
            return f'(global.set $mxcsr {operand(p, i, 0)})'
        if op == M.FNSTCW:
            # The sparse x87 subset uses the reset control word (round
            # to nearest, exceptions masked). FLDCW remains unsupported.
            return write(p, i, '(i64.const 895)')
        if op in (M.FNSTENV, M.FLDENV):
            # glibc feclearexcept saves, masks and restores the x87 status
            # word. No exceptions accumulate in our two-slot x87 model.
            if op == M.FNSTENV:
                mask = p.code.get(i.next_ip)
                restore = mask and p.code.get(mask.next_ip)
                if not restore or mask.mnemonic != M.AND or restore.mnemonic != M.FLDENV or \
                        address(p, i) != address(p, restore) or mask.memory_displacement != i.memory_displacement + 4:
                    raise NotImplementedError
                return f'(i64.store16 (call $ptr (i64.add {address(p, i)} (i64.const 4)) (i32.const 4094)) (i64.const 0))'
            return ''
        if op == M.FLD and i.op0_kind == Kind.MEMORY and width(i, 0) == 8:
            return f'(global.set $st1 (global.get $st0)) (global.set $st0 (f64.reinterpret_i64 {operand(p, i, 0)}))'
        if op == M.FSQRT:
            return '(global.set $st0 (f64.sqrt (global.get $st0)))'
        if op == M.FPREM:
            return '(global.set $st0 (call $remainder (global.get $st0) (global.get $st1)))'
    # GCC inlines a two-slot x87 remainder loop with a libm fallback.
    # Both paths return the full remainder so C2 (try again) is always clear.
    x87 = p.fmod or hasattr(p, 'mxcsr')
    if x87 and op == M.FLD and i.op0_kind == Kind.MEMORY and width(i, 0) == 4:
        x = f'(f32.reinterpret_i32 (i32.wrap_i64 {operand(p, i, 0)}))'
        return f'(global.set $st1 (global.get $st0)) (global.set $st0 (f64.promote_f32 {x}))'
    if p.fmod and op == M.FPREM:
        if p.imports[p.fmod] == 'fmodf':
            return f'''(global.set $st0 (f64.promote_f32 (call $api{p.fmod}
                (f32.demote_f64 (global.get $st0)) (f32.demote_f64 (global.get $st1)))))'''
        return f'(global.set $st0 (call $api{p.fmod} (global.get $st0) (global.get $st1)))'
    if x87 and op == M.FNSTSW and i.op0_register == R.AX:
        test = p.code[i.next_ip]
        if test.mnemonic == M.TEST and test.op0_register == R.AH and test.immediate8 == 4:
            return put(R.AX, '(i64.const 0)')
    if x87 and op == M.FSTP:
        if i.op0_register == R.ST1:
            return ''
        if i.op0_kind == Kind.MEMORY and width(i, 0) == 4:
            return write(p, i, '(i64.extend_i32_u (i32.reinterpret_f32 (f32.demote_f64 (global.get $st0))))')
        if i.op0_kind == Kind.MEMORY and width(i, 0) == 8:
            return write(p, i, '(i64.reinterpret_f64 (global.get $st0))')
    if op == M.RET and i.op_count == 0:
        return '(call $jump (call $pop)) (return_call $run)'
    if op in (M.CALL, M.JMP):
        push = f'(call $push (i64.const {p.base + i.next_ip}))' if op == M.CALL else ''
        if i.op0_kind == Kind.NEAR_BRANCH64:
            return f'{push} (return_call $b{i.near_branch_target})'
        return f'(call $jump {operand(p, i, 0)}) {push} (return_call $run)'
    if i.condition_code:
        test = condition(i.condition_code)
        if i.is_jcc_short_or_near:
            return f'(if {test} (then (return_call $b{i.near_branch_target})))'
        if i.op_count == 1:  # setcc
            return write(p, i, f'(i64.extend_i32_u {test})')
        return write(p, i, f'(select {operand(p, i, 1)} {operand(p, i, 0)} {test})')
    if op == M.PUSH:
        return f'(call $push {operand(p, i, 0)})'
    if op == M.POP and i.op0_kind == Kind.REGISTER:
        return put(i.op0_register, '(call $pop)')
    if op == M.LEAVE:
        return '(global.set $r4 (global.get $r5)) (global.set $r5 (call $pop))'
    if op == M.LEA:
        return put(i.op0_register, address(p, i))
    if op in (M.MOV, M.MOVZX, M.MOVSX, M.MOVSXD):
        value = operand(p, i, 1)
        if op in (M.MOVSX, M.MOVSXD):
            value = signed(width(i, 1), value)
        return write(p, i, value)
    if op in (M.CDQ, M.CQO):
        value = signed(4 if op == M.CDQ else 8, reg(R.RAX))
        return put(R.EDX if op == M.CDQ else R.RDX, f'(i64.shr_s {value} (i64.const 63))')
    if op == M.CBW:
        return put(R.AX, signed(1, reg(R.AL)))
    if op in (M.CWDE, M.CDQE):
        return put(R.EAX if op == M.CWDE else R.RAX, signed(2 if op == M.CWDE else 4, reg(R.RAX)))
    if op in ALU and (op != M.IMUL or i.op_count >= 2):
        return arithmetic(p, i)
    # No host thread can run in the middle of a lifted instruction.
    if op in (M.XCHG, M.XADD) and not p.flags[i.ip] and i.op1_kind == Kind.REGISTER:
        value = operand(p, i, 1)
        if op == M.XADD:
            value = f'(i64.add (local.get $a) {value})'
        return f'''(local.set $a {operand(p, i, 0)}) {write(p, i, value)}
            {put(i.op1_register, '(local.get $a)')}'''
    if op == M.CMPXCHG:
        return arithmetic(p, i)
    if op == M.CMPXCHG16B:
        return f'''(local.set $a (i64x2.extract_lane 0 {operand(p, i, 0)}))
            (local.set $b (i64x2.extract_lane 1 {operand(p, i, 0)}))
            (global.set $z (i32.and (i64.eq (global.get $r0) (local.get $a)) (i64.eq (global.get $r2) (local.get $b))))
            (if (global.get $z) (then {write(p, i, '(i64x2.replace_lane 1 (i64x2.splat (global.get $r3)) (global.get $r1))')})
              (else (global.set $r0 (local.get $a)) (global.set $r2 (local.get $b))))'''
    if op in (M.MUL, M.IMUL) and width(i, 0) == 1 and not p.flags[i.ip]:
        a, b = reg(R.AL), operand(p, i, 0)
        if op == M.IMUL:
            a, b = signed(1, a), signed(1, b)
        return put(R.AX, f'(i64.mul {a} {b})')
    if op == M.MUL and width(i, 0) == 4:
        return f'''(local.set $r (i64.mul {reg(R.EAX)} {operand(p, i, 0)}))
            {put(R.EAX, '(local.get $r)')}
            (global.set $r2 (i64.shr_u (local.get $r) (i64.const 32)))
            (global.set $c (i64.ne (global.get $r2) (i64.const 0)))
            (global.set $o (global.get $c))'''
    if op in (M.MUL, M.IMUL) and width(i, 0) == 8:
        high = '(call $high (global.get $r0) (local.get $b))'
        sign = '(i64.const 0)'
        if op == M.IMUL:
            # Each negative operand contributed one extra 2^64 to the
            # unsigned product. Subtract the other operand from its high half.
            high = f'''(i64.sub (i64.sub {high}
                (i64.and (i64.shr_s (global.get $r0) (i64.const 63)) (local.get $b)))
                (i64.and (i64.shr_s (local.get $b) (i64.const 63)) (global.get $r0)))'''
            sign = '(i64.shr_s (global.get $r0) (i64.const 63))'
        return f'''(local.set $b {operand(p, i, 0)})
            (global.set $r2 {high})
            (global.set $r0 (i64.mul (global.get $r0) (local.get $b)))
            (global.set $c (i64.ne (global.get $r2) {sign}))
            (global.set $o (global.get $c))'''
    if op in (M.DIV, M.IDIV):
        return divide(p, i)
    if op == M.NOT:
        return write(p, i, f'(i64.xor {operand(p, i, 0)} (i64.const -1))')
    if op == M.BSWAP:
        size = width(i, 0)
        value = f'(i64x2.splat {operand(p, i, 0)})'
        swapped = shuffle(value, ZERO, [*reversed(range(size)), *range(size, 16)])
        return write(p, i, f'(i64x2.extract_lane 0 {swapped})')
    if op == M.POPCNT and not p.flags[i.ip]:
        return write(p, i, f'(i64.popcnt {operand(p, i, 1)})')
    if op == M.TZCNT and width(i, 0) in (4, 8):
        count = '(i64.ctz (local.get $b))' if width(i, 0) == 8 else '(i64.extend_i32_u (i32.ctz (i32.wrap_i64 (local.get $b))))'
        return f'''(local.set $b {operand(p, i, 1)}) (global.set $c (i64.eqz (local.get $b)))
            (global.set $z (i32.and (i32.wrap_i64 (local.get $b)) (i32.const 1)))
            {write(p, i, count)}'''
    if op in (M.BSR, M.BSF):
        index = '(i64.sub (i64.const 63) (i64.clz (local.get $b)))' if op == M.BSR else '(i64.ctz (local.get $b))'
        return f'''(local.set $b {operand(p, i, 1)}) (global.set $z (i64.eqz (local.get $b)))
            (if (i32.eqz (global.get $z)) (then {write(p, i, index)}))'''
    # A register index on a memory bit string can also change the base
    # address. Only immediate memory offsets stay within the loaded word.
    if op in (M.BT, M.BTR, M.BTS, M.BTC) and (i.op0_kind == Kind.REGISTER or i.op1_kind == Kind.IMMEDIATE8):
        bit = f'(i64.and {operand(p, i, 1)} (i64.const {8 * width(i, 0) - 1}))'
        a = operand(p, i, 0)
        test = f'(global.set $c (i32.and (i32.wrap_i64 (i64.shr_u {a} {bit})) (i32.const 1)))'
        if op == M.BTR:
            test += write(p, i, f'(i64.and {a} (i64.rotl (i64.const -2) {bit}))')
        if op in (M.BTS, M.BTC):
            fn = 'or' if op == M.BTS else 'xor'
            test += write(p, i, f'(i64.{fn} {a} (i64.shl (i64.const 1) {bit}))')
        return test
    if op in (M.ROL, M.ROR) and not p.flags[i.ip] and width(i, 0) == 4:
        fn = 'rotl' if op == M.ROL else 'rotr'
        return write(p, i, f'(i64.extend_i32_u (i32.{fn} (i32.wrap_i64 {operand(p, i, 0)}) (i32.wrap_i64 {operand(p, i, 1)})))')
    if op in (M.ROL, M.ROR) and not p.flags[i.ip] and width(i, 0) == 8:
        fn = 'rotl' if op == M.ROL else 'rotr'
        return write(p, i, f'(i64.{fn} {operand(p, i, 0)} {operand(p, i, 1)})')
    if op in (M.ROL, M.ROR) and not p.flags[i.ip] and i.op1_kind == Kind.IMMEDIATE8:
        bits = 8 * width(i, 0)
        count = (i.immediate8 if op == M.ROL else -i.immediate8) % bits
        a = operand(p, i, 0)
        return write(p, i, f'(i64.or (i64.shl {a} (i64.const {count})) (i64.shr_u {a} (i64.const {bits-count})))')
    if op in (M.SHRD, M.SHLD) and not p.flags[i.ip] and width(i, 0) in (4, 8):
        bits = 8 * width(i, 0)
        first, second = ('shr_u', 'shl') if op == M.SHRD else ('shl', 'shr_u')
        # Wasm masks a shift by 64 to zero. With CL=0 the second
        # operand must supply no bits, rather than all 64 of them.
        value = f'''(i64.or (i64.{first} {operand(p, i, 0)} (local.get $b))
            (select (i64.const 0) (i64.{second} {operand(p, i, 1)} (i64.sub (i64.const {bits}) (local.get $b)))
                (i64.eqz (local.get $b))))'''
        return f'(local.set $b (i64.and {operand(p, i, 2)} (i64.const {bits-1})))' + write(p, i, value)
    if op == M.CMPSB and i.has_repe_prefix and not p.flags[i.ip] & ~(Flag.CF | Flag.ZF):
        return '''(block (loop (br_if 1 (i64.eqz (global.get $r1)))
            (local.set $a (i64.load8_u (call $ptr (global.get $r6) (i32.const 4095))))
            (local.set $b (i64.load8_u (call $ptr (global.get $r7) (i32.const 4095))))
            (global.set $r6 (i64.add (global.get $r6) (i64.const 1)))
            (global.set $r7 (i64.add (global.get $r7) (i64.const 1)))
            (global.set $r1 (i64.sub (global.get $r1) (i64.const 1)))
            (global.set $c (i64.lt_u (local.get $a) (local.get $b)))
            (global.set $z (i64.eq (local.get $a) (local.get $b))) (br_if 0 (global.get $z))))'''
    if i.is_string_instruction and op in (M.MOVSB, M.MOVSW, M.MOVSQ, M.MOVSD, M.STOSB, M.STOSD, M.STOSQ):
        # The System V ABI requires the direction flag clear at calls. An
        # explicit STD elsewhere in the code is an unsupported instruction.
        size = {M.MOVSB: 1, M.STOSB: 1, M.MOVSW: 2, M.MOVSD: 4, M.STOSD: 4}.get(op, 8)
        src = f'({LOAD[size]} (call $ptr (global.get $r6) (i32.const {PAGE-size})))'
        advance = f'(global.set $r6 (i64.add (global.get $r6) (i64.const {size})))'
        if op in (M.STOSB, M.STOSD, M.STOSQ):
            src, advance = '(global.get $r0)', ''
        move = f'''({STORE[size]} (call $ptr (global.get $r7) (i32.const {PAGE-size})) {src}) {advance}
            (global.set $r7 (i64.add (global.get $r7) (i64.const {size})))'''
        if not i.has_rep_prefix:
            return move
        return f'''(block (loop (br_if 1 (i64.eqz (global.get $r1))) {move}
            (global.set $r1 (i64.sub (global.get $r1) (i64.const 1))) (br 0)))'''
    if Reg.is_xmm(i.op0_register) or Reg.is_xmm(i.op1_register) or op in (M.CVTTSS2SI, M.CVTTSD2SI):
        return vector(p, i)
    raise NotImplementedError


def block(program, entry, keep):
    for pc in program.blocks[entry]:
        i = program.code[pc]
        try:
            yield instruction(program, i)
        except NotImplementedError:
            yield f'(call $unsupported (i32.const {pc})) unreachable'
    if i.flow_control in (Flow.NEXT, Flow.CONDITIONAL_BRANCH):
        yield f'(return_call $b{i.next_ip})' if i.next_ip in keep else 'unreachable'
