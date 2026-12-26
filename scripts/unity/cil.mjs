// Stack machine for the reachable CIL subset. Game object and component
// references share a scene id. The declaring type disambiguates their fields.
export function bind(methods, entities, host) {
  const fields = (ref, type) => (entities[ref] ?? ref).scripts[type];
  for (const [name, body] of Object.entries(methods)) {
    for (const [op, key] of body) {
      if (['call', 'callvirt', 'newobj'].includes(op) && !methods[key] && !host[key])
        throw Error(`${name}: missing binding for ${key}`);
    }
  }
  function invoke(name, ...args) {
    const code = methods[name], stack = [], locals = [];
    let pc = 0;
    for (let budget = 100000; budget; --budget) {
      const [op, a, b, result] = code[pc++];
      let x, y;
      switch (op) {
        case 'ldarg.0': case 'ldarg.1': case 'ldarg.2': stack.push(args[op.at(-1)]); break;
        case 'ldloc.0': case 'ldloc.1': case 'ldloc.2': case 'ldloc.3': stack.push(locals[op.at(-1)]); break;
        case 'stloc.0': case 'stloc.1': case 'stloc.2': case 'stloc.3': locals[op.at(-1)] = stack.pop(); break;
        case 'ldloc': stack.push(locals[a]); break;
        case 'stloc': locals[a] = stack.pop(); break;
        case 'ldloca': stack.push({get value() { return locals[a]; }, set value(v) { locals[a] = v; }}); break;
        case 'ldc.i4.m1': stack.push(-1); break;
        case 'ldc.i4.0': case 'ldc.i4.1': case 'ldc.i4.2': case 'ldc.i4.3': case 'ldc.i4.4':
        case 'ldc.i4.5': case 'ldc.i4.6': case 'ldc.i4.7': case 'ldc.i4.8': stack.push(+op.at(-1)); break;
        case 'ldc.r4': stack.push(Number(a)); break;
        case 'ldc.i4': case 'ldstr': stack.push(a); break;
        case 'ldnull': stack.push(0); break;
        case 'ldlen': stack.push(stack.pop().length); break;
        case 'ldelem.ref': y = stack.pop(); stack.push(stack.pop()[y]); break;
        case 'ldsfld': stack.push(host[`${a}.${b}`]); break;
        case 'ldfld': case 'ldflda':
          x = stack.pop();
          // A vector can be loaded directly or through a local's address.
          stack.push(a === 'Vector3' ? (x.value ?? x)[b] : fields(x, a)[b]);
          break;
        case 'stfld':
          y = stack.pop(); x = stack.pop();
          if (a === 'Vector3') x.value = {...x.value, [b]: y};
          else fields(x, a)[b] = y;
          break;
        case 'dup': stack.push(stack.at(-1)); break;
        case 'pop': stack.pop(); break;
        case 'conv.i4': stack.push(stack.pop() | 0); break;
        case 'conv.r4': stack.push(Math.fround(stack.pop())); break;
        case 'neg': stack.push(-stack.pop()); break;
        case 'add': stack.push(Math.fround(stack.pop() + stack.pop())); break;
        case 'mul': stack.push(Math.fround(stack.pop() * stack.pop())); break;
        case 'sub': y = stack.pop(); stack.push(Math.fround(stack.pop() - y)); break;
        case 'rem': y = stack.pop(); stack.push(Math.fround(stack.pop() % y)); break;
        case 'brtrue': if (stack.pop()) pc = a; break;
        case 'brfalse': if (!stack.pop()) pc = a; break;
        case 'leave': stack.length = 0; pc = a; break;
        case 'br': pc = a; break;
        case 'beq': if (stack.pop() === stack.pop()) pc = a; break;
        case 'switch': pc = a[stack.pop()] ?? pc; break;
        case 'blt': case 'blt.un': case 'ble.un': case 'bgt': case 'bgt.un': case 'bge.un': case 'bne.un':
          y = stack.pop(); x = stack.pop();
          if (op === 'blt' ? x < y : op === 'blt.un' ? !(x >= y) : op === 'ble.un' ? !(x > y) :
              op === 'bgt' ? x > y : op === 'bgt.un' ? !(x <= y) : op === 'bge.un' ? !(x < y) : x !== y) pc = a;
          break;
        case 'call': case 'callvirt': case 'newobj':
          x = stack.splice(stack.length - b, b);
          if (op === 'newobj' && methods[a]) {
            const type = a.slice(0, -'..ctor'.length);
            y = {type, scripts: {[type]: {}}};
            invoke(a, y, ...x);
          } else y = methods[a] ? invoke(a, ...x) : host[a](...x);
          if (result) stack.push(y);
          break;
        case 'ret': return stack.pop();
        default: throw Error(`${name} at ${pc - 1}: unsupported ${op}`);
      }
    }
    throw Error(`${name}: instruction budget exceeded`);
  }
  return invoke;
}
