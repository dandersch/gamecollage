"""Recover the block graph and lower a live Linux executable to WebAssembly."""

from bisect import bisect_left
import re
import struct
import subprocess

from record import MEMORY_MB


# The first MiB is private to the translation: one tag per memory page,
# then a profiling hit byte per basic block, independent of instruction size.
PAGE = 4096
COVER = (MEMORY_MB << 20) // PAGE


def section(binary, name):
    sections = subprocess.check_output(['readelf', '-SW', binary], text=True)
    match = re.search(rf' {re.escape(name)}\s+PROGBITS\s+(\w+)\s+(\w+)\s+(\w+)', sections)
    if not match:
        return 0, b''
    addr, offset, size = (int(x, 16) for x in match.groups())
    with open(binary, 'rb') as f:
        f.seek(offset)
        return addr, f.read(size)


def relocations(binary):
    text = subprocess.check_output(['readelf', '-Wr', binary], text=True)
    return {int(p, 16): int(v, 16) for p, v in re.findall(
        r'([0-9a-f]+)\s+\w+\s+R_\w+_RELATIVE\s+([0-9a-f]+)', text)}


def imports(text):
    return {int(pc, 16): name for pc, name in re.findall(r'([0-9a-f]+) <(\w+)@plt>:', text)}


class Program:
    def __init__(self, isa, binary, base, regs, regions, procedures=None, replacements=None, traces=()):
        self.isa, self.base, self.regs, self.regions = isa, base, regs, regions
        # Unwind ranges find address-taken functions with no direct caller.
        frames = subprocess.check_output(['readelf', '-wf', binary], text=True)
        functions = [(int(a, 16), int(b, 16)) for a, b in re.findall(r' FDE .* pc=(\w+)\.\.(\w+)', frames)]
        entries = {a for a, _ in functions}
        options = {}
        if traces:
            # Large executables can exhaust memory before profiling. Seed
            # the first lift with whole functions touched on training runs,
            # including all their unobserved branches and worker entries.
            observed = set()
            for path in traces:
                inside = False
                for line in path.read_text().splitlines():
                    if line.startswith('ob='):
                        inside = line[3:] == str(binary)
                    if inside and line.startswith('0x'):
                        observed.add(int(line.split()[0], 16))
            pcs = sorted(observed)
            options['ranges'] = sorted((a, b) for a, b in functions if bisect_left(pcs, a) < bisect_left(pcs, b))
            if not options['ranges']:
                raise ValueError('No profiled game functions')
            # An unobserved arm can call a helper (for example when a
            # timer expires). Include one hop of direct callees without
            # pulling in the entire startup and menu call graph.
            _, _, _, exits, _, _ = isa.decode(binary, **options)
            targets = {pc for edges in exits.values() for pc in edges}
            options['ranges'] = sorted(set(options['ranges']) | {(a, b) for a, b in functions if a in targets})
        code, self.end, self.imports, exits, references, calls = isa.decode(binary, **options)
        self.code, self.start = code, min(code)
        # Give resolved extension functions table slots just beyond .text.
        # They can be reached indirectly without any entry in the ELF PLT.
        self.external = {}
        for i, (addr, name) in enumerate((procedures or {}).items()):
            slot = self.end + i * isa.ALIGN
            self.external[slot] = addr
            self.imports[slot] = name
        for targets in exits.values():
            entries.update(targets)

        # A switch can enter in the middle of an otherwise straight-line block.
        # GCC emits tables of signed 32-bit displacements from their own base.
        ro, data = section(binary, '.rodata')
        callbacks = {}
        for pc, target in references.items():
            if target in code:
                callbacks[pc] = [target]
            elif ro <= target < ro + len(data):
                table = []
                for i in range(target - ro, len(data) - 3, 4):
                    dest = target + struct.unpack_from('<i', data, i)[0]
                    if dest not in code:
                        break
                    table.append(dest)
                if len(table) >= 2:
                    callbacks[pc] = table
            entries.update(callbacks.get(pc, ()))

        # Exits list all known successors, including call continuations. A
        # split at a callback or branch target adds a fall-through edge too.
        self.blocks, self.edges = {}, {}
        self.calls, self.branches = {}, {}
        entry = None
        for pc in code:
            if entry is None or pc in entries:
                if entry is not None:
                    self.edges[entry].append(pc)
                    self.branches[entry] = [pc]
                entry = pc
                self.blocks[entry], self.edges[entry] = [], []
            self.blocks[entry].append(pc)
            self.edges[entry].extend(callbacks.get(pc, ()))
            if pc in exits:
                self.edges[entry].extend(exits[pc])
                if pc in calls:
                    self.calls[entry] = exits[pc]
                elif exits[pc]:
                    self.branches[entry] = exits[pc]
                entry = None
        # A recipe may put the host boundary inside the engine. Stop following
        # that function's callees, but preserve its address for function pointers.
        self.stubs = list(self.external)
        for entry, name in (replacements or {}).items():
            if entry not in self.blocks:
                raise ValueError(f'Cannot replace a non-entry address: {entry:#x}')
            del self.blocks[entry], self.edges[entry]
            self.calls.pop(entry, None)
            self.branches.pop(entry, None)
            self.imports[entry] = name
            self.stubs.append(entry)
        if regs[1] - base not in self.blocks or COVER + len(self.blocks) > 0x100000:
            raise ValueError('Invalid resume point or too many blocks')

    def closure(self, tags, traps):
        # An unavailable host call always throws. Propagate that fact back
        # through direct calls (callee AND continuation must return) and
        # branches (either arm may return). A return or unresolved jump is
        # never evidence of a trap. Address-taken callbacks are not branches.
        blocked = {pc for pc, name in self.imports.items() if name in traps}
        while True:
            count = len(blocked)
            blocked.update(pc for pc, (target, after) in self.calls.items()
                           if target in blocked or after in blocked)
            blocked.update(pc for pc, targets in self.branches.items()
                           if all(t in blocked for t in targets))
            if len(blocked) == count:
                break
        pending = [pc for i, pc in enumerate(self.blocks) if tags[COVER + i]]
        hits, keep = len(pending), set()
        while pending:
            pc = pending.pop()
            if pc in keep or pc not in self.blocks:
                continue
            keep.add(pc)
            # Keep the call itself, its diagnostics and any callbacks. Only
            # the return edge (last) is impossible. Other entries still win.
            edges = self.edges[pc]
            if pc in self.calls and self.calls[pc][0] in blocked:
                edges = edges[:-1]
            pending.extend(edges)
        return hits, keep

    def lift(self, path, keep=None):
        profile = keep is None
        if profile:
            keep = self.blocks.keys()
        if self.regs[1] - self.base not in keep:
            raise ValueError('Cut lost its resume point')
        used = sorted({p for entry in keep for p in self.edges[entry] if p in self.imports} | set(self.stubs))
        module = ['(module', '(type $block (func))',
                  '(import "host" "unsupported" (func $unsupported (param i32)))',
                  '(import "host" "missing" (func $missing (param i32)))',
                  '(import "host" "high" (func $high (param i64 i64) (result i64)))']
        for target in used:
            name = self.imports[target]
            if name not in ('SDL_RenderPresent', 'SDL_GL_SwapWindow'):
                namespace, signature = self.isa.abi(name)
                module.append(f'(import "{namespace}" "{name}" (func $api{target} {signature}))')
        # Direct jumps become tail calls. Returns, switch tables and function
        # pointers use a table indexed by instruction address, never a JS loop.
        mark = '(i32.store8 (local.get $tag) (i32.const 2))' if profile else ''
        step = self.isa.ALIGN
        module.append(f'''
        (memory (export "memory") {MEMORY_MB * 16})
        (table {(self.end - self.start) // step + len(self.external)} funcref)
        (global $pc (export "pc") (mut i32) (i32.const {self.regs[1] & 0xffffffff}))
        (func $run (export "frame")
          (return_call_indirect (type $block)
            (i32.shr_u (i32.sub (global.get $pc) (i32.const {(self.base + self.start) & 0xffffffff}))
                       (i32.const {step.bit_length() - 1}))))
        (func $page (param $p i32) (local $tag i32)
          (local.set $tag (i32.shr_u (local.get $p) (i32.const 12)))
          (if (i32.eqz (i32.load8_u (local.get $tag))) (then (call $missing (local.get $p))))
          {mark})
        (func $addr (param $p i32) (param $limit i32) (result i32)
          (call $page (local.get $p))
          (if (i32.gt_u (i32.and (local.get $p) (i32.const 4095)) (local.get $limit))
            (then (call $page (i32.add (local.get $p) (i32.const 4096)))))
          (local.get $p))''')
        module.extend(self.isa.prelude(self, used))
        # A direct call into an unprofiled function must stop at that
        # instruction, just like an unpopulated indirect table entry.
        cold = {p for entry in keep for p in self.edges[entry] if p not in self.blocks and p not in self.imports}
        for target in sorted(cold):
            module.append(f'(func $b{target} (call $unsupported (i32.const {target})) unreachable)')
        for slot in self.stubs:
            module.append(f'(elem (i32.const {(slot - self.start) // step}) $b{slot})')
        for i, entry in enumerate(self.blocks):
            if entry not in keep:
                continue
            index = (entry - self.start) // step
            module.append(f'(elem (i32.const {index}) $b{entry}) (func $b{entry} {self.isa.LOCALS}')
            if profile:
                module.append(f'(i32.store8 (i32.const {COVER + i}) (i32.const 1))')
            module.extend(self.isa.block(self, entry, keep))
            module.append(')')
        module.append(')')
        subprocess.run(['wat2wasm', '--enable-tail-call', '-', '-o', path],
                       input='\n'.join(module), text=True, check=True)
