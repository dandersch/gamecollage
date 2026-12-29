"""Lift a warmed System V function across disjoint DSOs and anonymous JIT code."""
from copy import copy
import ctypes
from functools import cache
import gc
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
import zlib

from iced_x86 import (Decoder, FlowControl as Flow, InstructionInfoFactory, Mnemonic, OpAccess, OpKind,
                      Register as R, RegisterExt as Reg)
import unicorn
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_INSN, UC_HOOK_MEM_UNMAPPED
from unicorn.x86_const import (UC_X86_INS_SYSCALL, UC_X86_REG_FS_BASE, UC_X86_REG_MXCSR,
                               UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RIP, UC_X86_REG_RSI, UC_X86_REG_RSP,
                               UC_X86_REG_RDX, UC_X86_REG_RBX, UC_X86_REG_RBP, UC_X86_REG_R12,
                               UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R15, UC_X86_REG_XMM0)

import amd64
from lift import PAGE


# The guest sees a private stack followed by one exchange page. Enter with
# RDI pointing at the exchange page, and return to a sentinel. Leave room
# below the exchange page for deep script interpreters and physics queries.
STACK, IO, STOP = 0x10000, 0x110000, 0x111000
BLOCK_LIMIT = 5_000_000
SYS_FUTEX, WAIT_PRIVATE, WAKE_PRIVATE = 202, 128, 129
# Register forms where Unicorn 2.1.4 differs from the desktop CPU: it
# reduces dot products left to right and uses exact division for RCPPS.
SIMD = re.compile(rb'\x66[\x40-\x4f]?\x0f\x3a\x40[\xc0-\xff][\xf0-\xff]|[\x40-\x4f]?\x0f\x53[\xc0-\xff]')
# Both threads suspend inside the same libc syscall() wrapper. It compares
# RAX and returns; the caller only expects the System V nonvolatile state.
SAVED = dict(r3=UC_X86_REG_RBX, r4=UC_X86_REG_RSP, r5=UC_X86_REG_RBP, r12=UC_X86_REG_R12,
             r13=UC_X86_REG_R13, r14=UC_X86_REG_R14, r15=UC_X86_REG_R15,
             fs=UC_X86_REG_FS_BASE, mxcsr=UC_X86_REG_MXCSR)


def reader(fd, initial=None):
    def read(addr):
        if initial and addr in initial:
            return zlib.decompress(initial[addr])
        return os.pread(fd, PAGE, addr)
    return read


def low_register(reg):
    # AH..BH don't overlap the low byte. Never defer a stack pointer.
    if Reg.is_gpr(reg) and not R.AH <= reg <= R.BH and Reg.full_register(reg) != R.RSP:
        return Reg.full_register(reg)


def address_sources(program):
    # A register must have the same producer on every incoming path. Start
    # with no facts, including at loop headers and indirect entry points.
    parents = {entry: [] for entry in program.blocks}
    roots = {program.entry}
    operations = {}
    info = InstructionInfoFactory()
    for entry, block in program.blocks.items():
        ops = operations[entry] = []
        for pc in block:
            i = program.code[pc]
            writes = [Reg.full_register(u.register) for u in info.info(i).used_registers()
                      if Reg.is_gpr(u.register) and u.access not in (OpAccess.READ, OpAccess.COND_READ)]
            if writes or i.op1_kind == OpKind.MEMORY:
                ops.append((i, writes))
        # A call target may have other callers. Only propagate to the
        # return site, and only through System V nonvolatile registers.
        call = i.flow_control in (Flow.CALL, Flow.INDIRECT_CALL)
        if i.flow_control == Flow.CALL:
            roots.add(i.near_branch_target)
        if i.mnemonic == Mnemonic.SYSCALL:
            roots.add(i.next_ip)
        for target in ([i.next_ip] if call else program.edges[entry]):
            if target in parents:
                parents[target].append(entry)
    for root in roots:
        parents[root] = []

    outputs, sources = {}, {}
    pending = program.blocks
    while pending:
        changed = set()
        for entry in pending:
            pred = parents[entry]
            live = outputs.get(pred[0], {}).copy() if pred else {}
            for other in pred[1:]:
                live = {r: pc for r, pc in live.items() if outputs.get(other, {}).get(r) == pc}
            for i, writes in operations[entry]:
                if i.op1_kind == OpKind.MEMORY:
                    sources[i.ip] = entry, live.get(i.memory_index or i.memory_base)
                src = live.get(Reg.full_register(i.op1_register)) if Reg.is_gpr(i.op1_register) else None
                for r in writes:  # includes partial and implicit writes
                    live.pop(r, None)
                dst = i.op0_register
                if i.mnemonic == Mnemonic.MOV and src is not None:
                    # A 32-bit move is lossless only for a 32-bit result.
                    if Reg.is_gpr64(dst) or (Reg.is_gpr32(dst) and amd64.width(program.code[src], 0) == 4):
                        live[Reg.full_register(dst)] = src
                elif i.mnemonic == Mnemonic.LEA and Reg.is_gpr64(dst):
                    live[dst] = i.ip
                elif (i.mnemonic == Mnemonic.AND and Reg.is_gpr(dst) and Reg.size(dst) >= 4
                      and i.op1_kind != OpKind.MEMORY):
                    live[Reg.full_register(dst)] = i.ip
                elif i.mnemonic in (Mnemonic.MUL, Mnemonic.DIV) and amd64.width(i, 0) >= 4:
                    live[R.RDX] = i.ip
            last = program.code[program.blocks[entry][-1]]
            if last.flow_control in (Flow.CALL, Flow.INDIRECT_CALL):
                live = {r: pc for r, pc in live.items() if r in (R.RBX, R.RBP, R.R12, R.R13, R.R14, R.R15)}
            if live != outputs.get(entry, {}):
                outputs[entry] = live
                changed.update(target for target in program.edges[entry] if target in operations)
        pending = sorted(changed)
    return sources


def indexed_loads(program):
    sources = address_sources(program)
    for pc, (entry, origin) in sources.items():
        load = program.code[pc]
        if load.mnemonic not in (Mnemonic.MOV, Mnemonic.MOVZX, Mnemonic.MOVSXD) or load.memory_segment in (R.FS, R.GS):
            continue
        address = load
        if not load.memory_index:
            address = program.code.get(origin)
            if not address or address.mnemonic != Mnemonic.LEA:
                continue
        if (address.memory_displacement or not address.memory_index
                or address.memory_base == address.memory_index or not Reg.is_gpr64(address.memory_base)):
            continue
        block, producer = sources[address.ip]
        source = program.code.get(producer)
        if not source:
            continue
        width = amd64.width(load, 1)
        scale = address.memory_index_scale
        # A mask, high half of unsigned x*n or remainder of x/n bounds the index.
        if (source.mnemonic in (Mnemonic.AND, Mnemonic.MUL, Mnemonic.DIV)
                and not load.memory_displacement and scale == width):
            yield source, address, load
        # lea i,[j+j*k]; lea p,[base+i*s] selects a record, not a
        # bounded array. Its conditional fields are hints, never reads.
        elif (source.mnemonic == Mnemonic.LEA and source.memory_base == source.memory_index
              and not source.memory_displacement and block != entry
              and 0 < load.memory_displacement <= (1 + source.memory_index_scale)*scale - width):
            yield source, address, load


def field_loads(code):
    # Compilers preserve neighboring fields when assigning just a few
    # bits. Only defer a missing byte when a mask immediately follows.
    loads = {}
    for pc, i in code.items():
        if (i.mnemonic not in (Mnemonic.MOV, Mnemonic.MOVZX) or i.op1_kind != OpKind.MEMORY
                or amd64.width(i, 1) != 1):
            continue
        mask = code.get(i.next_ip)
        if not mask or mask.mnemonic not in (Mnemonic.AND, Mnemonic.TEST) or mask.op1_kind != OpKind.IMMEDIATE8:
            continue
        reg = low_register(i.op0_register)
        if reg and low_register(mask.op0_register) == reg:
            loads[pc] = reg
    return loads


def field_checks(program, i, info, pending, load):
    # Each shadow is the set of unknown bits in the low byte. A block
    # can stop checking a register once it has been overwritten or checked
    # in full. A copy can make it partial again, even across a branch.
    dst, src = low_register(i.op0_register), low_register(i.op1_register)
    if i.mnemonic == Mnemonic.MOVZX and src in pending and dst:
        pending.add(dst)
        return [f'(global.set $u{dst} (global.get $u{src}))'], None

    # Include implicit uses and address calculations. A load can write
    # the very register it used as a pointer, so reads take precedence.
    uses = {}
    for u in info.info(i).used_registers():
        reg = low_register(u.register)
        if reg in pending:
            uses[reg] = uses.get(reg, False) or u.access != OpAccess.WRITE
    if i.mnemonic == Mnemonic.SYSCALL:
        uses = dict.fromkeys(pending, True)  # also covers a worker switch

    checks, replacement = [], None
    for reg, read in uses.items():
        shadow = f'$u{reg}'
        if not read:
            if reg != load:
                checks.append(f'(global.set {shadow} (i32.const 0))')
        elif dst == reg and i.mnemonic == Mnemonic.TEST and i.op1_kind == OpKind.IMMEDIATE8:
            checks.append(f'(if (i32.and (global.get {shadow}) (i32.const {i.immediate8})) '
                          f'(then (call $miss (i64.const {i.ip})) unreachable))')
            continue
        elif (dst == reg and i.mnemonic in (Mnemonic.AND, Mnemonic.OR) and not program.flags[i.ip]
              and i.op1_kind != OpKind.MEMORY):
            # A known register operand cannot introduce new unknown bits.
            # With an immediate we can also discard the bits it replaces.
            if i.op1_kind != OpKind.REGISTER:
                mask = i.immediate(1)
                keep = (mask if i.mnemonic == Mnemonic.AND else ~mask) & 255
                checks.append(f'(global.set {shadow} (i32.and (global.get {shadow}) (i32.const {keep})))')
            continue
        elif (src == reg and i.mnemonic == Mnemonic.MOV and i.op0_kind == OpKind.MEMORY
              and amd64.width(i, 1) == 1 and reg not in (low_register(i.memory_base), low_register(i.memory_index))):
            replacement = f'(call $putfield {amd64.address(program, i)} {amd64.reg(i.op1_register)} (global.get {shadow}))'
            continue
        elif dst == reg and i.mnemonic == Mnemonic.PUSH:
            # A push can reserve alignment space that is never read. Only
            # the low byte of the register can carry an unknown field.
            replacement = f'''(call $push {amd64.reg(i.op0_register)})
                (if (global.get {shadow}) (then (call $spill (global.get $r4) (global.get {shadow}))))'''
            continue
        else:
            checks.append(f'(if (global.get {shadow}) (then (call $miss (i64.const {i.ip})) unreachable))')
        pending.remove(reg)
    if load:
        pending.add(load)
        checks.append(f'(local.set $bptr (call $ptr {amd64.address(program, i)} (i32.const 4095)))')
        checks.append(f'(global.set $u{load} (call $unknown (local.get $bptr)))')
        replacement = amd64.put(i.op0_register, '(i64.load8_u (local.get $bptr))')
    return checks, replacement


def parked_worker(pid, name):
    # The process is already group-stopped. Read the parked worker's Linux
    # x86-64 user_regs_struct and user_fpregs_struct without running a job.
    task, = [t for t in Path(f'/proc/{pid}/task').iterdir() if (t / 'comm').read_text().strip().lower() == name.lower()]
    tid = int(task.name)
    libc = ctypes.CDLL(None, use_errno=True)

    def ptrace(request, data=None):
        if libc.ptrace(request, tid, 0, data) == -1:
            raise OSError(ctypes.get_errno(), f'Cannot inspect {name}')

    ptrace(16)  # PTRACE_ATTACH
    try:
        os.waitpid(tid, 0)
        regs = (ctypes.c_uint64 * 27)()
        fp = (ctypes.c_uint32 * 128)()
        ptrace(12, regs)  # PTRACE_GETREGS
        ptrace(14, fp)    # PTRACE_GETFPREGS
    finally:
        ptrace(17)  # PTRACE_DETACH
    if (regs[15], regs[13]) != (SYS_FUTEX, WAIT_PRIVATE):
        raise ValueError(f'Expected {name} asleep in a private futex wait')
    return dict(futex=regs[14], resume=regs[16], r15=regs[0], r14=regs[1], r13=regs[2], r12=regs[3],
                r5=regs[4], r3=regs[5], r4=regs[19], fs=regs[21], mxcsr=fp[6])


@cache
def coverage():
    package = Path(unicorn.__file__).parent
    with TemporaryDirectory() as tmp:
        lib = Path(tmp) / 'coverage.so'
        subprocess.run(['gcc', '-O3', '-fPIC', '-shared', '-I', package / 'include',
                        Path(__file__).with_name('coverage.c'), package / 'lib/libunicorn.so.2', '-o', lib], check=True)
        return ctypes.CDLL(str(lib))


def reciprocal(bits):
    # Intel RCPPS indexes the top 11 fraction bits. At the center of
    # bin i the normalized input is (4097 + 2*i)/4096. Round its inverse
    # to units of 1/8192 before rescaling. Rounding via float32 first
    # gives the wrong answer for e.g. 0x3ffc0000.
    sign, exp = bits & 0x80000000, (bits >> 23) & 255
    if not exp:
        return sign | 0x7f800000
    if exp == 255 and bits & 0x7fffff:
        return bits | 0x400000
    if exp >= 253:
        return sign
    divisor = 4097 + 2*((bits >> 12) & 2047)
    rounded = ((1 << 25) + divisor//2) // divisor
    return sign | (((252-exp) << 23) + (rounded << 11))


def simd(cpu, addr, size, decoded):
    # A byte match in data or inside another instruction isn't enough.
    insn, original = decoded
    if size != insn.len or cpu.mem_read(addr, size) != original:
        return
    a, b = (UC_X86_REG_XMM0 + r - amd64.R.XMM0 for r in (insn.op0_register, insn.op1_register))
    if insn.mnemonic == Mnemonic.RCPPS:
        lanes = struct.unpack('<4I', cpu.reg_read(b).to_bytes(16, 'little'))
        result = struct.pack('<4I', *map(reciprocal, lanes))
    else:
        left, right = (struct.unpack('<4f', cpu.reg_read(r).to_bytes(16, 'little')) for r in (a, b))
        f32 = ctypes.c_float
        x, y, z, w = (f32(u*v).value for u, v in zip(left, right))
        total = f32(f32(x+y).value + f32(z+w).value).value
        result = struct.pack('<4f', *(total if insn.immediate8 & 1 << i else 0 for i in range(4)))
    cpu.reg_write(a, int.from_bytes(result, 'little'))
    cpu.reg_write(UC_X86_REG_RIP, addr + size)


class Trace:
    base = 0  # the decoder sees absolute, relocated PCs

    def __init__(self, entry, fs, mxcsr, read_page, worker=None, origin=0):
        self.entry, self.mxcsr, self.read_page = entry, mxcsr, read_page
        self.worker = worker
        self.origin = origin
        self.regs = [0] * 16 + [fs]
        self.pages, self.reads, self.sizes = {}, {}, {}
        self.changed_code = None

    def fork(self):
        # Page contents are immutable. A lift decodes into fresh tables,
        # so only the three dictionaries changed by merge need copying.
        candidate = copy(self)
        candidate.pages, candidate.reads, candidate.sizes = self.pages.copy(), self.reads.copy(), self.sizes.copy()
        return candidate

    def merge(self, pages, reads, sizes):
        """Union reads from alternate executions of the same stopped process."""
        self.pages.update(pages)
        for pc, size in sizes.items():
            self.sizes[pc] = max(size, self.sizes.get(pc, 0))
        for addr, mask in reads.items():
            self.reads[addr] = self.reads.get(addr, 0) | mask

    def train(self, inputs, *, resume=None, bookmarks=None):
        # Unicorn's ctypes callbacks form cycles. Python's allocation
        # counters miss the native emulator and its mapped guest pages.
        gc.collect()
        # Each route starts in a clean address space. Keep the union of
        # touched instructions and initial data, never the resulting state.
        cpu = Uc(UC_ARCH_X86, UC_MODE_64)
        cpu.reg_write(UC_X86_REG_FS_BASE, self.regs[16])
        cpu.reg_write(UC_X86_REG_MXCSR, self.mxcsr)
        cpu.mem_map(STACK, STOP - STACK + PAGE)
        parked = [self.worker[key] for key in SAVED] if self.worker else None
        changes = {}
        if resume:
            active, parked, stack, changes = resume
            cpu.reg_write_batch(list(zip(SAVED.values(), active)))
            cpu.mem_write(STACK, zlib.decompress(stack))

        def fault(cpu, kind, addr, size, value, user):
            page = addr & -PAGE
            if page not in self.pages:
                self.pages[page] = self.read_page(page)
                if len(self.pages[page]) != PAGE:
                    raise ValueError(f'Short page at {page:#x}')
            cpu.mem_map(page, PAGE)
            # Decode and slice against the original checkpoint, even when
            # this branch starts with a page modified by the common prefix.
            cpu.mem_write(page, zlib.decompress(changes[page]) if page in changes else self.pages[page])
            for match in SIMD.finditer(self.pages[page]):
                pc = page + match.start()
                insn = Decoder(64, match.group(), ip=pc).decode()
                cpu.hook_add(unicorn.UC_HOOK_CODE, simd, (insn, match.group()), pc, pc)
            return True

        records = {}

        @ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_uint64)
        def allocate(page):
            if page not in records:
                records[page] = bytearray(PAGE * 3)
            return ctypes.addressof(ctypes.c_char.from_buffer(records[page]))

        working = False

        def syscall(cpu, user):
            nonlocal parked, working
            number, op, addr, val, pc = cpu.reg_read_batch([UC_X86_REG_RAX, UC_X86_REG_RSI, UC_X86_REG_RDI,
                                                            UC_X86_REG_RDX, UC_X86_REG_RIP])
            if number == SYS_FUTEX:
                if self.worker and addr == self.worker['futex'] and pc + 2 == self.worker['resume']:
                    if working and op == WAIT_PRIVATE:
                        if int.from_bytes(cpu.mem_read(addr, 4), 'little') != val & 0xffffffff:
                            cpu.reg_write(UC_X86_REG_RAX, -11)  # EAGAIN
                            return
                    elif working or op != WAKE_PRIVATE or val != 1:
                        raise ValueError(f'Unexpected futex transition {op} at {pc:#x}')
                    active = cpu.reg_read_batch(list(SAVED.values()))
                    cpu.reg_write_batch(list(zip(SAVED.values(), parked)))
                    parked = active
                    cpu.reg_write(UC_X86_REG_RAX, int(working))
                    working = not working
                    return
                if op == WAKE_PRIVATE:
                    cpu.reg_write(UC_X86_REG_RAX, 0)
                    return
            raise ValueError(f'Unsupported syscall {number} at {pc:#x}')

        cpu.hook_add(UC_HOOK_INSN, syscall, None, 1, 0, UC_X86_INS_SYSCALL)
        cpu.hook_add(UC_HOOK_MEM_UNMAPPED, fault)
        hooks = coverage()
        slots = ctypes.create_string_buffer(hooks.cache_size())
        err = hooks.attach(cpu._uch, slots, allocate)
        if err:
            raise unicorn.UcError(err)
        try:
            for tick, data in enumerate(inputs):
                if len(data) > PAGE:
                    raise ValueError('Input exceeds exchange page')
                cpu.mem_write(IO - 8, struct.pack('<Q', STOP) + data)
                cpu.reg_write(UC_X86_REG_RDI, IO)
                cpu.reg_write(UC_X86_REG_RSP, IO - 8)
                # Count blocks in the existing hook rather than tracing
                # every instruction just to bound a stalled guest.
                ctypes.c_uint.from_buffer(slots).value = BLOCK_LIMIT
                cpu.emu_start(self.entry, STOP)
                pc = cpu.reg_read(UC_X86_REG_RIP)
                if pc != STOP or working:
                    raise RuntimeError(f'Tick {tick}: did not return at {pc:#x}')
                if bookmarks is not None and tick+1 in bookmarks:
                    # Only the private tracer can consume these checkpoints.
                    # At the function boundary both threads are quiescent.
                    dirty = changes.copy()
                    for page, original in self.pages.items():
                        current = cpu.mem_read(page, PAGE)
                        if current != original:
                            dirty[page] = zlib.compress(current, 1)
                        else:
                            dirty.pop(page, None)
                    bookmarks[tick+1] = (cpu.reg_read_batch(list(SAVED.values())), parked,
                                         zlib.compress(cpu.mem_read(STACK, STOP-STACK), 1), dirty)
                yield bytes(cpu.mem_read(IO, len(data)))
        finally:
            # Also flush when a route stops early. A split load can report
            # the read before the second page fault has been handled.
            for page, record in records.items():
                if STACK <= page < STOP or page not in self.pages:
                    continue
                mask = int.from_bytes(record[:PAGE], 'little')
                if mask:
                    self.reads[page] = self.reads.get(page, 0) | mask
                if record.count(0, PAGE) != PAGE * 2:
                    # A lazy JIT can fill an empty code page or patch a call
                    # target. Only compare executed bytes: a writable data
                    # slot next to a function is not self-modifying code.
                    live = cpu.mem_read(page, PAGE)
                    before = self.pages[page]
                    for off, size in enumerate(memoryview(record)[PAGE:].cast('H')):
                        if size > PAGE:
                            raise ValueError(f'Cannot decode block at {page+off:#x}')
                        if size:
                            if off + size > len(before):
                                before += self.pages[page + PAGE]
                                live += cpu.mem_read(page + PAGE, PAGE)
                            if live[off:off+size] != before[off:off+size]:
                                # Mono also patches a call's displacement
                                # after resolving it. The original thunk is
                                # executable and was itself traced. A newly
                                # generated method has no such original.
                                old = before[off:off+size]
                                last = list(Decoder(64, old, ip=page+off))[-1]
                                if not (last.flow_control == Flow.CALL and last.len == 5 and
                                        old[:-4] == live[off:off+size-4]):
                                    self.changed_code = page + off
                            self.sizes[page+off] = max(size, self.sizes.get(page+off, 0))

    def decode(self):
        self.code, self.edges, self.blocks = {}, {}, {}
        for pc, size in sorted(self.sizes.items()):
            page = pc & -PAGE
            data = self.pages[page][pc-page:]
            if len(data) < size:
                data += self.pages[page + PAGE]
            block = self.blocks[pc] = []
            for i in Decoder(64, data[:size], ip=pc):
                if i.ip != pc and i.ip in self.sizes:
                    break
                if i.is_invalid:
                    raise ValueError(f'Bad instruction at {i.ip:#x}')
                self.code[i.ip] = i
                block.append(i.ip)
            i = self.code[block[-1]]
            edges = self.edges[pc] = []
            if i.op0_kind == OpKind.NEAR_BRANCH64:
                edges.append(i.near_branch_target)
            if i.flow_control in (Flow.NEXT, Flow.CONDITIONAL_BRANCH, Flow.CALL, Flow.INDIRECT_CALL):
                edges.append(i.next_ip)

    def collect_reads(self, mask):
        """Merge only the initial bytes read by an instrumented Wasm run."""
        if len(mask) != len(self.pages) * PAGE:
            raise ValueError('Read mask does not match the captured address space')
        for j, addr in enumerate(sorted(self.pages)):
            bits = int.from_bytes(mask[j*PAGE:(j+1)*PAGE], 'little')
            if bits:
                self.reads[addr] = self.reads.get(addr, 0) | bits

    def bind(self, stage):
        # A live repair can grow the dispatch tables and insert new pages
        # anywhere in the image. Keep guest page identities for just the
        # graphics records, so every version can resolve them independently.
        addresses = [word*4 for word in stage.get('rigid', stage.get('poseWords', []))]
        addresses.extend(addr for _, addr, _ in stage.get('poseFlags', []))
        if not addresses:
            return
        pages = sorted(self.pages)
        anchors = {}
        for address in addresses:
            index = (address - self.image) // PAGE
            if not 0 <= index < len(pages):
                raise ValueError('Graphics binding outside the captured image')
            anchors[index] = str(pages[index])
        stage['posePages'] = dict(image=self.image, pages=anchors)

    def lift(self, path, *, survey=False, tables=None):
        self.decode()
        # Two full-width dictionaries. A PC and a page from unrelated
        # libraries may share all 32 low bits. Probe until an exact match
        # or an empty slot; never dispatch to a nearby captured block.
        pages = sorted(self.pages)
        offset = STOP + PAGE
        start = offset + sum(16 << (len(keys).bit_length() + 1) for keys in (self.blocks, pages))
        self.image = start
        space = len(pages)*PAGE
        # An unaligned 16-byte load fits in a 32-bit window of the validity
        # bitmap. Pad the last window even when it ends on a Wasm page.
        size = start + space + (space if survey else (space + STOP - STACK)//8 + 3)
        before, profile = {}, []
        if survey and tables is not None:
            # Sample the last lookup at each load PC per completed step.
            # Capture operands before arithmetic or LEA overwrites them.
            fields = set()
            for source, address, load in indexed_loads(self):
                if source.mnemonic == Mnemonic.LEA:
                    fields.add((address.ip, load.memory_displacement))
                    continue
                slot = size + 24*len(tables)
                tables.append((load.ip, address.memory_index_scale, source.mnemonic == Mnemonic.AND))
                if source.mnemonic == Mnemonic.AND:
                    mask = amd64.operand(self, source, 1)
                    if source.op1_kind == OpKind.REGISTER:
                        low = f'(i64.eqz (i64.and {mask} (i64.add {mask} (i64.const 1))))'
                        mask = f'(select {mask} {amd64.reg(source.op0_register)} {low})'
                    bound = f'(i64.add {mask} (i64.const 1))'
                else:
                    bound = amd64.operand(self, source, 0)
                # A branch may skip the load. Publish only at the consumer,
                # and discard a saved LEA if a nested call replaced it.
                profile.append(f'(global $bound{slot} (mut i64) (i64.const 0))')
                before.setdefault(source.ip, []).append(f'(global.set $bound{slot} {bound})')
                base, index = amd64.reg(address.memory_base), amd64.reg(address.memory_index)
                if address is not load:
                    profile.append(f'(global $base{slot} (mut i64) (i64.const 0)) (global $index{slot} (mut i64) (i64.const 0))')
                    before.setdefault(address.ip, []).append(f'(global.set $base{slot} {base}) (global.set $index{slot} {index})')
                    base, index = f'(global.get $base{slot})', f'(global.get $index{slot})'
                sample = f'''(i64.store (i32.const {slot}) (global.get $bound{slot}))
                    (i64.store (i32.const {slot+8}) {base})
                    (i64.store (i32.const {slot+16}) {index})'''
                if address is not load:
                    expected = f'(i64.add {base} (i64.mul {index} (i64.const {address.memory_index_scale})))'
                    sample = f'(if (i64.eq {expected} {amd64.address(self, load)}) (then {sample}))'
                before.setdefault(load.ip, []).append(sample)
            size += 24*len(tables)
            profile.append(f'(global (export "lookups") i32 (i32.const {len(tables)}))')
            for pc, displacement in sorted(fields):
                ptr = amd64.address(self, self.code[pc])
                before.setdefault(pc, []).append(f'(call $hint (i64.add {ptr} (i64.const {displacement})))')
            if fields:
                # A collision only costs an input probe. Never dereference
                # a predicted field or put it in the read bitmap.
                profile.append(f'''(global (export "hints") i32 (i32.const {size}))
                  (func $hint (param $p i64) (local $at i32)
                    (local.set $at (i32.add (i32.const {size}) (i32.and (i32.const 65520)
                      (i32.shr_u (i32.mul (i32.wrap_i64 (local.get $p)) (i32.const 2654435761)) (i32.const 16)))))
                    (i64.store (local.get $at) (local.get $p))
                    (i32.store offset=8 (local.get $at) (global.get $stamp)))''')
                size += 4096*16
            # Only score decisions with an uncompiled arm. Keep the best
            # approach per route, outside both the image and the read mask.
            start_branches = size
            for entry, block in self.blocks.items():
                jump = self.code[block[-1]]
                if not jump.is_jcc_short_or_near or all(t in self.blocks for t in self.edges[entry]):
                    continue
                # Even without a comparable predicate, reaching a rare
                # decision gives us a useful prefix to mutate.
                gap = '(f32.const 0)'
                prev = self.code[block[-2]] if len(block) > 1 else None
                if prev and prev.mnemonic == Mnemonic.CMP:
                    # The lowerer has already narrowed both CMP operands.
                    # Subtract before converting so nearby pointers stay distinct.
                    a, b = '(local.get $a)', '(local.get $b)'
                    if jump.condition_code in (amd64.CC.L, amd64.CC.LE, amd64.CC.G, amd64.CC.GE):
                        width = amd64.width(prev, 0)
                        a, b = amd64.signed(width, a), amd64.signed(width, b)
                    gap = f'(f32.convert_i64_s (i64.sub {a} {b}))'
                elif prev and prev.mnemonic == Mnemonic.TEST:
                    gap = '(f32.convert_i64_u (i64.popcnt (local.get $r)))'
                elif prev and prev.mnemonic in (Mnemonic.COMISS, Mnemonic.UCOMISS, Mnemonic.COMISD, Mnemonic.UCOMISD):
                    t = 'f32' if prev.mnemonic in (Mnemonic.COMISS, Mnemonic.UCOMISS) else 'f64'
                    lanes = 'f32x4' if t == 'f32' else 'f64x2'
                    x = f'({lanes}.extract_lane 0 {amd64.reg(prev.op0_register)})'
                    y = amd64.scalar(prev, amd64.operand(self, prev, 1), t)
                    gap = f'({t}.sub {x} {y})'
                    if t == 'f64':
                        gap = f'(f32.demote_f64 {gap})'
                before.setdefault(jump.ip, []).append(f'(call $approach (i32.const {size}) (f32.abs {gap}))')
                size += 8
            if size > start_branches:
                profile.append(f'''(global (export "branches") i32 (i32.const {start_branches}))
                  (global (export "branchCount") i32 (i32.const {(size-start_branches)//8}))
                  (func $approach (param $at i32) (param $gap f32)
                    (if (i32.eq (global.get $stamp) (i32.const 255)) (then return))
                    (if (f32.ne (local.get $gap) (local.get $gap)) (then return))
                    (if (f32.gt (f32.load offset=4 (local.get $at)) (f32.const 0)) (then
                      (if (f32.ge (local.get $gap) (f32.load (local.get $at))) (then return))))
                    (f32.store (local.get $at) (local.get $gap))
                    (f32.store offset=4 (local.get $at) (f32.convert_i32_u (global.get $stamp))))''')
        module = ['(module (type $block (func))',
                  '(import "host" "miss" (func $miss (param i64)))',
                  f'(memory (export "memory") {(size + 65535)//65536})',
                  f'(table {len(self.blocks)} funcref)', *profile]
        for name, keys, values in [('code', self.blocks, range(len(self.blocks))),
                                   ('page', pages, range(start, start + PAGE*len(pages), PAGE))]:
            bits = len(keys).bit_length() + 1
            mask = (1 << bits) - 1
            prime = 0x9e3779b97f4a7c15
            table = bytearray(16 << bits)
            for key, value in zip(keys, values):
                slot = ((key * prime) >> (64-bits)) & mask
                while table[16*slot+12]:
                    slot = (slot + 1) & mask
                struct.pack_into('<QII', table, 16*slot, key, value, 1)
            module.append(segment(offset, table))
            module.append(f'''(func ${name} (param $key i64) (result i32) (local $slot i32) (local $at i32)
              (local.set $slot (i32.wrap_i64 (i64.shr_u (i64.mul (local.get $key) (i64.const {prime})) (i64.const {64-bits}))))
              (loop
                (local.set $at (i32.add (i32.const {offset}) (i32.shl (local.get $slot) (i32.const 4))))
                (if (i32.eqz (i32.load offset=12 (local.get $at))) (then (call $miss (local.get $key)) unreachable))
                (if (i64.eq (i64.load (local.get $at)) (local.get $key)) (then (return (i32.load offset=8 (local.get $at)))))
                (local.set $slot (i32.and (i32.add (local.get $slot) (i32.const 1)) (i32.const {mask})))
                (br 0)) unreachable)''')
            offset += len(table)
        assert offset == start
        module.append('(export "page" (func $page))')
        if survey:
            # The authoring process supplies the complete original pages in
            # memory, never in the deliverable. A parallel byte map records
            # reads, including split loads and those before a later trap.
            module.append(f'''(global (export "image") i32 (i32.const {start}))
              (global (export "reads") i32 (i32.const {start+space}))
              (global $stamp (export "stamp") (mut i32) (i32.const 255))
              (func $read (param $p i64) (param $limit i32) (result i32) (local $at i32)
                (local.set $at (call $ptr (local.get $p) (local.get $limit)))
                (if (i32.ge_u (local.get $at) (i32.const {start})) (then
                  (memory.fill (i32.add (local.get $at) (i32.const {space})) (global.get $stamp)
                    (i32.sub (i32.const 4096) (local.get $limit)))))
                (local.get $at))''')
        else:
            # The mask covers actual reads and explicitly verified empty
            # slots. Zero padding elsewhere is still unknown to the player.
            valid = start + space
            # Bound pose searches to translated pages, excluding the call
            # stack, exchange page, dispatch tables and byte validity map.
            module.append(f'''(global (export "image") i32 (i32.const {start}))
              (global (export "valid") i32 (i32.const {valid}))''')
            low = int.from_bytes(b'\1' * (PAGE//8), 'little')
            for j, page in enumerate(pages):
                mask = self.reads.get(page, 0)
                if not mask:
                    continue
                data = int.from_bytes(self.pages[page], 'little') & mask
                if data:
                    module.append(segment(start + j * PAGE, data.to_bytes(PAGE, 'little')))
                lanes = mask.to_bytes(PAGE, 'little')
                bits = sum((int.from_bytes(lanes[i::8], 'little') & low) << i for i in range(8))
                module.append(segment(valid + j * (PAGE//8), bits.to_bytes(PAGE//8, 'little')))
            # Leave the private stack on the fast path until a partial
            # register spills. Its validity bits follow the image bitmap.
            stack_bits = valid + space//8
            module.append(f'''(global $checked (export "checked") (mut i32) (i32.const {start}))
              (func $bitmap (param $at i32) (result i32)
                (i32.add (select (i32.const {valid - start//8}) (i32.const {stack_bits - STACK//8})
                  (i32.ge_u (local.get $at) (i32.const {start}))) (i32.shr_u (local.get $at) (i32.const 3))))
              (func $read (param $p i64) (param $limit i32) (result i32) (local $at i32) (local $bits i32)
                (local.set $at (call $ptr (local.get $p) (local.get $limit)))
                (if (i32.ge_u (local.get $at) (global.get $checked)) (then
                  (local.set $bits (i32.shl
                    (i32.sub (i32.shl (i32.const 1) (i32.sub (i32.const 4096) (local.get $limit))) (i32.const 1))
                    (i32.and (local.get $at) (i32.const 7))))
                  (if (i32.ne (local.get $bits) (i32.and (local.get $bits) (i32.load (call $bitmap (local.get $at)))))
                    (then (call $miss (local.get $p)) unreachable))))
                (local.get $at))
              (func $mark (param $at i32) (param $bits i32) (local $word i32)
                (if (i32.ge_u (local.get $at) (global.get $checked)) (then
                  (local.set $word (call $bitmap (local.get $at)))
                  (i32.store (local.get $word) (i32.or (i32.load (local.get $word))
                    (i32.shl (local.get $bits) (i32.and (local.get $at) (i32.const 7))))))))''')
            # Evaluate the source before marking the destination. A string
            # move can read and write overlapping ranges in the same step.
            for width, store in amd64.STORE.items():
                module.append(f'''(func ${store} (param $at i32) (param $v {store.split('.')[0]})
                    ({store} (local.get $at) (local.get $v))
                    (call $mark (local.get $at) (i32.const {(1 << width)-1})))''')
        loads = {} if survey else field_loads(self.code)
        registers = set(loads.values())
        if loads:
            # Only masked loads and register-to-register copies can
            # introduce partial values. At step entry RDI is always new.
            registers.update(low_register(i.op0_register) for i in self.code.values()
                             if i.mnemonic == Mnemonic.MOVZX and low_register(i.op1_register))
            registers.discard(None)
        module.extend(amd64.prelude(self, [], [f'''
          (global $pc (export "pc") (mut i64) (i64.const 0))
          (global $budget (mut i32) (i32.const 0))
          (global $mxcsr (export "mxcsr") (mut i64) (i64.const {self.mxcsr}))
          (func $jump (param $p i64) (global.set $pc (local.get $p)))
          (func $run
            (if (i64.eq (global.get $pc) (i64.const {STOP})) (then return))
            (return_call_indirect (type $block) (call $code (global.get $pc))))
          (func $ptr (param $p i64) (param $limit i32) (result i32) (local $off i32)
            (if (i64.lt_u (i64.sub (local.get $p) (i64.const {STACK})) (i64.const {STOP-STACK}))
              (then (return (i32.wrap_i64 (local.get $p)))))
            (local.set $off (i32.and (i32.wrap_i64 (local.get $p)) (i32.const 4095)))
            (if (i32.gt_u (local.get $off) (local.get $limit))
              (then (drop (call $page (i64.and (i64.add (local.get $p) (i64.const 4096)) (i64.const -4096))))))
            (i32.add (call $page (i64.and (local.get $p) (i64.const -4096))) (local.get $off)))
          (func (export "step") (result i32)
            (global.set $budget (i32.const {BLOCK_LIMIT}))
            (global.set $r7 (i64.const {IO})) (global.set $r4 (i64.const {IO}))
            {f'(global.set $u{R.RDI} (i32.const 0))' if R.RDI in registers else ''}
            (call $push (i64.const {STOP})) (call $b{self.entry}) (i32.const {IO}))
          (global (export "origin") i32 (i32.const {self.origin}))
          (global (export "io") i32 (i32.const {IO}))''']))
        if self.worker:
            for key in SAVED:
                module.append(f'(global $saved_{key} (export "saved_{key}") (mut i64) (i64.const {self.worker[key]}))')
            module.append('''(global $working (mut i32) (i32.const 0))
                (global $wakes (export "wakes") (mut i32) (i32.const 0))
                (func $switch (local $tmp i64)''')
            for key in SAVED:
                module.append(f'''(local.set $tmp (global.get ${key})) (global.set ${key} (global.get $saved_{key}))
                               (global.set $saved_{key} (local.get $tmp))''')
            module.append('''(global.set $r0 (i64.extend_i32_u (global.get $working)))
                (global.set $wakes (i32.add (global.get $wakes) (global.get $working)))
                (global.set $working (i32.eqz (global.get $working))))''')
        if loads:
            info = InstructionInfoFactory()
            for reg in sorted(registers):
                module.append(f'(global $u{reg} (export "u{reg}") (mut i32) (i32.const 0))')
            # Cache partial bytes below the guest stack. Only the full-byte
            # bitmap licenses normal reads. Losing a cache entry loses
            # coverage, never data: a tag mismatch means all bits unknown.
            module.append(f'''(func $slot (param $at i32) (result i32)
                (i32.and (i32.shr_u (i32.mul (local.get $at) (i32.const 2654435761)) (i32.const 16)) (i32.const {STACK-8})))
              (func $unknown (param $at i32) (result i32) (local $s i32)
                (if (i32.lt_u (local.get $at) (global.get $checked)) (then (return (i32.const 0))))
                (if (i32.and (i32.load8_u (call $bitmap (local.get $at)))
                      (i32.shl (i32.const 1) (i32.and (local.get $at) (i32.const 7)))) (then (return (i32.const 0))))
                (local.set $s (call $slot (local.get $at)))
                (select (i32.load offset=4 (local.get $s)) (i32.const 255)
                  (i32.eq (i32.load (local.get $s)) (local.get $at))))
              (func $spill (param $p i64) (param $u i32) (local $at i32) (local $s i32)
                ;; A worker pushes into mapped pages with an existing bitmap.
                (local.set $at (call $ptr (local.get $p) (i32.const 4088)))
                (if (i32.lt_u (local.get $at) (i32.const {start})) (then
                  (if (i32.gt_u (local.get $at) (i32.const {IO-8})) (then (call $miss (local.get $p)) unreachable))
                  (if (i32.ne (global.get $checked) (i32.const {STACK})) (then
                    (memory.fill (i32.const {stack_bits}) (i32.const 255) (i32.const {(STOP-STACK)//8}))
                    (global.set $checked (i32.const {STACK}))))))
                (local.set $s (call $bitmap (local.get $at)))
                (i32.store8 (local.get $s) (i32.and (i32.load8_u (local.get $s))
                  (i32.rotl (i32.const -2) (i32.and (local.get $at) (i32.const 7)))))
                (call $remember (local.get $at) (local.get $u)))
              (func $putfield (param $p i64) (param $v i64) (param $u i32) (local $at i32)
                (local.set $at (call $ptr (local.get $p) (i32.const 4095)))
                (if (i32.eqz (local.get $u)) (then (call $i64.store8 (local.get $at) (local.get $v)) (return)))
                (if (i32.eqz (call $unknown (local.get $at))) (then (call $miss (local.get $p)) unreachable))
                (i64.store8 (local.get $at) (local.get $v))
                (call $remember (local.get $at) (local.get $u)))
              (func $remember (param $at i32) (param $u i32) (local $s i32)
                (local.set $s (call $slot (local.get $at)))
                (i32.store (local.get $s) (local.get $at))
                (i32.store offset=4 (local.get $s) (local.get $u)))''')
        cold = {target for edges in self.edges.values() for target in edges if target not in self.blocks}
        for target in cold:
            module.append(f'(func $b{target} (call $miss (i64.const {target})) unreachable)')
        for n, (entry, block) in enumerate(self.blocks.items()):
            module.append(f'(elem (i32.const {n}) $b{entry}) (func $b{entry} {amd64.LOCALS}')
            if loads:
                module.append('(local $bptr i32)')
                pending = registers.copy()
            # Missing initial bytes can leave the guest spinning on an
            # otherwise covered path. Bound playback as well as training.
            module.append(f'''(if (i32.eqz (global.get $budget)) (then (call $miss (i64.const {entry})) unreachable))
                (global.set $budget (i32.sub (global.get $budget) (i32.const 1)))''')
            for pc in block:
                i = self.code[pc]
                if pc in before:
                    module.extend(before[pc])
                if loads:
                    checks, replacement = field_checks(self, i, info, pending, loads.get(pc))
                    module.extend(checks)
                    if replacement:
                        module.append(replacement)
                        continue
                if i.mnemonic == Mnemonic.SYSCALL:
                    module.append(f'(if (i64.ne (global.get $r0) (i64.const {SYS_FUTEX})) (then unreachable))')
                    if self.worker and i.next_ip == self.worker['resume']:
                        module.append(f'''(if (i64.eq (global.get $r7) (i64.const {self.worker['futex']})) (then
                          (if (global.get $working) (then
                            (if (i64.ne (global.get $r6) (i64.const {WAIT_PRIVATE})) (then unreachable))
                            (if (i32.ne (i32.load (call $ptr (global.get $r7) (i32.const 4092))) (i32.wrap_i64 (global.get $r2)))
                              (then (global.set $r0 (i64.const -11)) (return_call $b{i.next_ip}))))
                          (else (if (i32.or (i64.ne (global.get $r6) (i64.const {WAKE_PRIVATE}))
                                            (i64.ne (global.get $r2) (i64.const 1))) (then unreachable))))
                          (call $switch) (return_call $b{i.next_ip})))''')
                    module.append(f'''(if (i64.ne (global.get $r6) (i64.const {WAKE_PRIVATE})) (then unreachable))
                        (global.set $r0 (i64.const 0)) (return_call $b{i.next_ip})''')
                    continue
                try:
                    module.append(amd64.instruction(self, i))
                except NotImplementedError:
                    raise ValueError(f'Unsupported {pc:#x}: {i}') from None
            if i.flow_control in (Flow.NEXT, Flow.CONDITIONAL_BRANCH):
                module.append(f'(return_call $b{i.next_ip})')
            module.append(')')
        module.append(')')
        wat = '\n'.join(module)
        # Instrument guest accesses only, not the lookup tables or bitmap.
        wat = re.sub(r'(\(\w+\.load\w* \(call )\$ptr ', r'\1$read ', wat)
        if not survey:
            wat = re.sub(r'\((\w+\.store\w*) \(call \$ptr ', r'(call $\1 (call $ptr ', wat)
        subprocess.run(['wat2wasm', '--enable-tail-call', '-', '-o', path],
                       input=wat, text=True, check=True)


def segment(offset, data):
    offset += len(data) - len(data.lstrip(b'\0'))
    encoded = ''.join(f'\\{b:02x}' for b in data.strip(b'\0'))
    return f'(data (i32.const {offset}) "{encoded}")'
