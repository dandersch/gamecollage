"""Lift RV64 Linux basic blocks to Wasm. The browser never decodes instructions."""

import re
import struct
import subprocess

from record import MEMORY_MB


# QEMU leaves the bottom MiB unmapped. Reserve it for one tag per guest
# page and, in the profiling build only, one hit byte per halfword of code.
PAGE = 4096
COVER = MEMORY_MB * 1024 * 1024 // PAGE
BRANCH = {'beq': 'eq', 'bne': 'ne', 'blt': 'lt_s', 'bge': 'ge_s', 'bltu': 'lt_u', 'bgeu': 'ge_u'}
LOAD = {'ld': ('load', 8), 'lw': ('load32_s', 4), 'lwu': ('load32_u', 4),
        'lh': ('load16_s', 2), 'lhu': ('load16_u', 2), 'lb': ('load8_s', 1),
        'lbu': ('load8_u', 1), 'fld': ('load', 8)}
STORE = {'sd': ('store', 8), 'sw': ('store32', 4), 'sh': ('store16', 2),
         'sb': ('store8', 1), 'fsd': ('store', 8)}
ALU = {'add': 'add', 'sub': 'sub', 'mul': 'mul', 'or': 'or', 'and': 'and', 'xor': 'xor',
       'sll': 'shl', 'srl': 'shr_u', 'sra': 'shr_s', 'div': 'div_s', 'divu': 'div_u',
       'rem': 'rem_s', 'remu': 'rem_u'}


def expand(op, args):
    """Normalize the compressed instructions printed by binutils with no aliases."""
    if not op.startswith('c.'):
        return op, args
    op = op[2:]
    if op == 'j':
        return 'jal', ['x0', *args]
    if op in ('jr', 'jalr'):
        return 'jalr', ['x0' if op == 'jr' else 'x1', f'0({args[0]})']
    if op in ('beqz', 'bnez'):
        return op[:-1], [args[0], 'x0', args[1]]
    if op == 'addi4spn':
        return 'addi', args
    if op == 'addi16sp':
        op = 'addi'
    if op in ('add', 'addw', 'sub', 'subw', 'addi', 'addiw', 'andi', 'and', 'or', 'xor',
              'slli', 'srli', 'srai'):
        return op, [args[0], *args]
    return op.removesuffix('sp'), args


def read(binary):
    text = subprocess.check_output(['riscv64-linux-gnu-objdump', '-d', '-z', '-j', '.plt',
                                    '-j', '.text', '-M', 'numeric,no-aliases', binary], text=True)
    if 'file format elf64-littleriscv' not in text:
        raise ValueError('Expected a little-endian RV64 executable')
    imports = {int(pc, 16): name for pc, name in re.findall(r'([0-9a-f]+) <(\w+)@plt>:', text)}
    # Unwind ranges also find address-taken functions with no direct caller.
    frames = subprocess.check_output(['readelf', '-wf', binary], text=True)
    entries = {int(pc, 16) for pc in re.findall(r' FDE .* pc=(\w+)\.\.', frames)}
    # objdump resolves PC-relative address materialization. A load can
    # instead reference a GOT slot relocated by the Linux dynamic loader.
    relocs = subprocess.check_output(['readelf', '-Wr', binary], text=True)
    relative = {int(p, 16): int(v, 16) for p, v in re.findall(
        r'([0-9a-f]+)\s+\w+\s+R_RISCV_RELATIVE\s+([0-9a-f]+)', relocs)}
    references = {}
    code = {}
    for line in text.split('Disassembly of section .text:')[1].splitlines():
        match = re.match(r'\s*([0-9a-f]+):\s+([0-9a-f]+)\s+(\S+)(?:\s+(\S+))?', line)
        if not match:
            continue
        addr, raw, op, operands = match.groups()
        pc = int(addr, 16)
        after = pc + len(raw) // 2
        op, args = expand(op, operands.split(',') if operands else [])
        code[pc] = op, args, after
        if op in BRANCH or op == 'jal':
            entries.add(int(args[-1], 16))
        if op in BRANCH or op in ('jal', 'jalr'):
            entries.add(after)
        ref = re.search(r'# ([0-9a-f]+) ', line)
        if ref and op in ('addi', 'ld'):
            p = int(ref[1], 16)
            references[pc] = relative.get(p, 0) if op == 'ld' else p

    # A switch can enter in the middle of an otherwise straight-line block.
    # GCC emits tables of signed 32-bit displacements from their own base.
    sections = subprocess.check_output(['readelf', '-SW', binary], text=True)
    section = re.search(r'\.rodata\s+PROGBITS\s+(\w+)\s+(\w+)\s+(\w+)', sections)
    ro, data = 0, b''
    if section:
        ro, offset, size = (int(x, 16) for x in section.groups())
        with open(binary, 'rb') as f:
            f.seek(offset)
            data = f.read(size)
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
    blocks = {}
    for pc in code:
        if not blocks or pc in entries:
            block = blocks[pc] = []
        block.append(pc)
    return code, blocks, imports, callbacks


def closure(program, hits):
    """Follow both arms, calls and addresses of callbacks in reachable code."""
    code, blocks, _, callbacks = program
    keep = set()
    pending = list(hits)
    while pending:
        pc = pending.pop()
        if pc in keep or pc not in blocks:
            continue
        keep.add(pc)
        for p in blocks[pc]:
            pending.extend(callbacks.get(p, ()))
        op, args, after = code[blocks[pc][-1]]
        if op in BRANCH or op == 'jal':
            pending.append(int(args[-1], 16))
        if op not in ('jal', 'jalr') or args[0] != 'x0':
            pending.append(after)
    return keep


def value(operand):
    if operand == 'x0':
        return '(i64.const 0)'
    if operand[0] in 'xf':
        return f'(global.get ${operand})'
    return f'(i64.const {operand})'


def write(reg, expr):
    return f'(drop {expr})' if reg == 'x0' else f'(global.set ${reg} {expr})'


def address(operand):
    offset, reg = operand[:-1].split('(')
    return f'(i32.add (i32.wrap_i64 {value(reg)}) (i32.const {offset}))'


def arithmetic(op, a, b):
    # RV64 *W operations discard high bits before computing and sign extend
    # even unsigned results. Wasm masks shift counts to the operand width.
    word = op.endswith('w')
    k = 'i32' if word else 'i64'
    if word:
        a, b = f'(i32.wrap_i64 {a})', f'(i32.wrap_i64 {b})'
    instr = ALU[op.removesuffix('w').removesuffix('i')]
    expr = f'({k}.{instr} {a} {b})'
    # RISC-V defines division by zero and MIN / -1; Wasm traps instead.
    if instr == 'div_s':
        expr = (f'(if (result {k}) ({k}.eq {b} ({k}.const -1)) '
                f'(then ({k}.sub ({k}.const 0) {a})) (else {expr}))')
    if instr.startswith(('div', 'rem')):
        zero = a if instr.startswith('rem') else f'({k}.const -1)'
        expr = f'(if (result {k}) ({k}.eqz {b}) (then {zero}) (else {expr}))'
    return f'(i64.extend_i32_s {expr})' if word else expr


def instruction(pc, op, args, link):
    if op in ('li', 'mv'):
        return write(args[0], value(args[1]))
    if op in ('lui', 'auipc'):
        n = int(args[1], 0) << 12
        if n >= 1 << 31:
            n -= 1 << 32
        return write(args[0], f'(i64.const {n + (pc if op == "auipc" else 0)})')
    if op in LOAD or op in STORE:
        instr, size = LOAD[op] if op in LOAD else STORE[op]
        p = f'(call $addr {address(args[1])} (i32.const {PAGE - size}))'
        if op in LOAD:
            return write(args[0], f'(i64.{instr} {p})')
        return f'(i64.{instr} {p} {value(args[0])})'
    if op in BRANCH:
        cond = f'(i64.{BRANCH[op]} {value(args[0])} {value(args[1])})'
        return f'(if {cond} (then (return_call $b{int(args[2], 16)})))'
    if op in ('jal', 'jalr'):
        save = '' if args[0] == 'x0' else write(args[0], f'(i64.const {link})')
        if op == 'jal':
            return f'{save} (return_call $b{int(args[1], 16)})'
        # The link destination may also be the base register.
        return f'(global.set $pc (i32.and {address(args[1])} (i32.const -2))) {save} (return_call $run)'
    if op in ('slt', 'slti', 'sltu', 'sltiu'):
        cmp = 'lt_u' if op.endswith('u') else 'lt_s'
        return write(args[0], f'(i64.extend_i32_u (i64.{cmp} {value(args[1])} {value(args[2])}))')
    if op.removesuffix('w').removesuffix('i') in ALU:
        return write(args[0], arithmetic(op, value(args[1]), value(args[2])))
    if op == 'mulhu':
        return write(args[0], f'(call $high {value(args[1])} {value(args[2])})')
    # Keep floating registers as bits for loads, stores and the initial image.
    if op == 'fcvt.d.w':
        return write(args[0], f'(i64.reinterpret_f64 (f64.convert_i32_s (i32.wrap_i64 {value(args[1])})))')
    if op == 'fcvt.w.d' and args[2:] == ['rtz']:
        return write(args[0], f'(i64.extend_i32_s (i32.trunc_f64_s (f64.reinterpret_i64 {value(args[1])})))')
    if op in ('fadd.d', 'flt.d'):
        a, b = (f'(f64.reinterpret_i64 {value(r)})' for r in args[1:])
        if op == 'flt.d':
            return write(args[0], f'(i64.extend_i32_u (f64.lt {a} {b}))')
        return write(args[0], f'(i64.reinterpret_f64 (f64.add {a} {b}))')
    # Unused code may contain instructions outside the supported ISA. Never
    # approximate one on a live path, including an untested branch in play.
    return f'(call $unsupported (i32.const {pc})) unreachable'


def lift(program, base, regs, path, keep=None):
    code, blocks, imports, _ = program
    profile = keep is None
    if profile:
        keep = blocks.keys()
    start = min(code)
    end = code[max(code)][2]
    if regs[1] - base not in keep or COVER + (end - start) // 2 > 0x100000:
        raise ValueError('Invalid resume point or oversized text section')
    used = {int(args[1], 16) for entry in keep for op, args, _ in [code[blocks[entry][-1]]]
            if op == 'jal' and int(args[1], 16) in imports}
    module = ['(module', '(type $block (func))',
              '(import "host" "unsupported" (func $unsupported (param i32)))',
              '(import "host" "missing" (func $missing (param i32)))',
              '(import "host" "high" (func $high (param i64 i64) (result i64)))']
    for target in sorted(used):
        if imports[target] != 'SDL_RenderPresent':
            module.append(f'(import "lib" "{imports[target]}" (func $api{target} '
                          '(param i32 i32 i32 i32 i32 i32 i32 i32) (result i32)))')
    # Direct jumps become tail calls. A table indexed by halfword handles
    # returns, switch tables and function pointers without a JS trampoline.
    mark = '(i32.store8 (local.get $tag) (i32.const 2))' if profile else ''
    module.append(f'''
    (memory (export "memory") {MEMORY_MB * 16})
    (table {(end - start) // 2} funcref)
    (global $pc (export "pc") (mut i32) (i32.const {regs[1]}))
    (func $run (export "frame")
      (return_call_indirect (type $block)
        (i32.shr_u (i32.sub (global.get $pc) (i32.const {base + start})) (i32.const 1))))
    (func $page (param $p i32) (local $tag i32)
      (local.set $tag (i32.shr_u (local.get $p) (i32.const 12)))
      (if (i32.eqz (i32.load8_u (local.get $tag))) (then (call $missing (local.get $p))))
      {mark})
    (func $addr (param $p i32) (param $limit i32) (result i32)
      (call $page (local.get $p))
      (if (i32.gt_u (i32.and (local.get $p) (i32.const 4095)) (local.get $limit))
        (then (call $page (i32.add (local.get $p) (i32.const 4096)))))
      (local.get $p))''')
    for i, reg in enumerate(regs):
        name = f'x{i}' if i < 32 else f'f{i-32}'
        module.append(f'(global ${name} (export "{name}") (mut i64) (i64.const {reg}))')
    params = ' '.join(f'(i32.wrap_i64 (global.get $x{i}))' for i in range(10, 18))
    for target in sorted(used):
        module.append(f'(func $b{target} (global.set $pc (i32.wrap_i64 (global.get $x1)))')
        if imports[target] != 'SDL_RenderPresent':
            module.append(write('x10', f'(i64.extend_i32_s (call $api{target} {params}))'))
            module.append('(return_call $run)')
        module.append(')')  # Present returns to the browser, with PC ready for the next frame.
    for entry in sorted(keep):
        index = (entry - start) // 2
        module.append(f'(elem (i32.const {index}) $b{entry}) (func $b{entry}')
        if profile:
            module.append(f'(i32.store8 (i32.const {COVER + index}) (i32.const 1))')
        for pc in blocks[entry]:
            op, args, after = code[pc]
            module.append(instruction(base + pc, op, args, base + after))
        if op not in ('jal', 'jalr'):
            module.append(f'(return_call $b{after})' if after in keep else 'unreachable')
        module.append(')')
    module.append(')')
    subprocess.run(['wat2wasm', '--enable-tail-call', '-', '-o', path],
                   input='\n'.join(module), text=True, check=True)
