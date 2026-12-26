"""Lift RV64 Linux basic blocks to Wasm. The browser never decodes instructions."""

import re
import subprocess

from lift import PAGE, imports, relocations


ALIGN = 2
LOCALS = ''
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


def decode(binary):
    text = subprocess.check_output(['riscv64-linux-gnu-objdump', '-d', '-z', '-j', '.plt',
                                    '-j', '.text', '-M', 'numeric,no-aliases', binary], text=True)
    if 'file format elf64-littleriscv' not in text:
        raise ValueError('Expected a little-endian RV64 executable')
    # objdump resolves PC-relative address materialization. A load can
    # instead reference a GOT slot relocated by the Linux dynamic loader.
    relative = relocations(binary)
    references, exits, code, calls = {}, {}, {}, set()
    for line in text.split('Disassembly of section .text:')[1].splitlines():
        match = re.match(r'\s*([0-9a-f]+):\s+([0-9a-f]+)\s+(\S+)(?:\s+(\S+))?', line)
        if not match:
            continue
        addr, raw, op, operands = match.groups()
        pc = int(addr, 16)
        after = pc + len(raw) // 2
        op, args = expand(op, operands.split(',') if operands else [])
        code[pc] = op, args, after
        if op in BRANCH:
            exits[pc] = [int(args[-1], 16), after]
        elif op in ('jal', 'jalr'):
            exits[pc] = [int(args[1], 16)] if op == 'jal' else []
            if args[0] != 'x0':
                if op == 'jal':
                    calls.add(pc)
                exits[pc].append(after)
        ref = re.search(r'# ([0-9a-f]+) ', line)
        if ref and op in ('addi', 'ld'):
            p = int(ref[1], 16)
            references[pc] = relative.get(p, 0) if op == 'ld' else p
    return code, after, imports(text), exits, references, calls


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


def abi(name):
    return 'lib', '(param i32 i32 i32 i32 i32 i32 i32 i32) (result i32)'


def prelude(program, used):
    for i, reg in enumerate(program.regs):
        name = f'x{i}' if i < 32 else f'f{i-32}'
        yield f'(global ${name} (export "{name}") (mut i64) (i64.const {reg}))'
    params = ' '.join(f'(i32.wrap_i64 (global.get $x{i}))' for i in range(10, 18))
    for target in used:
        yield f'(func $b{target} (global.set $pc (i32.wrap_i64 (global.get $x1)))'
        if program.imports[target] not in ('SDL_RenderPresent', 'SDL_GL_SwapWindow'):
            yield write('x10', f'(i64.extend_i32_s (call $api{target} {params}))')
            yield '(return_call $run)'
        yield ')'  # Present returns to the browser, with PC ready for the next frame.


def block(program, entry, keep):
    for pc in program.blocks[entry]:
        op, args, after = program.code[pc]
        yield instruction(program.base + pc, op, args, program.base + after)
    if op not in ('jal', 'jalr'):
        yield f'(return_call $b{after})' if after in keep else 'unreachable'
