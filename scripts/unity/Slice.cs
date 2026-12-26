// Read only the unmodified release assembly. Follow managed calls within the
// selected components; everything else must resolve against the browser host.
using System;
using System.Collections.Generic;
using System.Json;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

class Slice {
    static string Key(MethodReference method) {
        var key = method.DeclaringType.Name + "." + method.Name;
        if (key == "Random.Range") key += "." + method.ReturnType.Name;
        return key;
    }

    static void Main(string[] args) {
        var module = ModuleDefinition.ReadModule(args[0]);
        var methods = new JsonObject();
        var scripts = (JsonObject)JsonValue.Load(System.IO.File.OpenRead(args[1]))["scripts"];
        var pending = new Queue<MethodDefinition>();
        foreach (var script in scripts)
            foreach (JsonValue name in (JsonArray)script.Value)
                pending.Enqueue(module.GetType(script.Key).Methods.Single(m => m.Name == (string)name));
        foreach (JsonValue iterator in (JsonArray)JsonValue.Parse(args[2]))
            pending.Enqueue(module.GetType((string)iterator).Methods.Single(m => m.Name == "MoveNext"));

        var seen = new Dictionary<string, MethodDefinition>();
        while (pending.Count != 0) {
            var method = pending.Dequeue();
            string key = Key(method);
            if (seen.ContainsKey(key)) {
                if (seen[key] != method) throw new NotSupportedException("Overload: " + key);
                continue;
            }
            seen.Add(key, method);
            var code = method.Body.Instructions;
            // The only cleanup we can elide is List<T>.Enumerator.Dispose().
            foreach (var handler in method.Body.ExceptionHandlers) {
                var start = code.IndexOf(handler.HandlerStart);
                if (handler.HandlerType != ExceptionHandlerType.Finally || code.IndexOf(handler.HandlerEnd) != start + 4 ||
                    code[start].OpCode.Code != Code.Ldloca_S || code[start + 1].OpCode.Code != Code.Constrained ||
                    !code[start + 1].Operand.ToString().StartsWith("System.Collections.Generic.List`1/Enumerator") ||
                    code[start + 2].Operand.ToString() != "System.Void System.IDisposable::Dispose()" ||
                    code[start + 3].OpCode.Code != Code.Endfinally) throw new NotSupportedException(key);
            }
            var body = new JsonArray();
            foreach (var ins in code) {
                var op = ins.OpCode.Name;
                if (op.EndsWith(".s")) op = op.Substring(0, op.Length - 2);
                var row = new JsonArray(op);
                var arg = ins.Operand;
                if (arg is MethodReference) {
                    var callee = (MethodReference)arg;
                    if (scripts.ContainsKey(callee.DeclaringType.FullName)) pending.Enqueue(callee.Resolve());
                    if (op == "newobj" && callee.DeclaringType.IsNested &&
                        scripts.ContainsKey(callee.DeclaringType.DeclaringType.FullName)) {
                        pending.Enqueue(callee.Resolve());
                        pending.Enqueue(callee.DeclaringType.Resolve().Methods.Single(m => m.Name == "MoveNext"));
                    }
                    row.Add(Key(callee));
                    row.Add(callee.Parameters.Count + (callee.HasThis && op != "newobj" ? 1 : 0));
                    row.Add(op == "newobj" || callee.ReturnType.MetadataType != MetadataType.Void);
                } else if (arg is FieldReference) {
                    var field = (FieldReference)arg;
                    row.Add(field.DeclaringType.Name);
                    row.Add(field.Name);
                } else if (arg is Instruction[]) row.Add(new JsonArray(((Instruction[])arg).Select(t => (JsonValue)code.IndexOf(t))));
                else if (arg is Instruction) row.Add(code.IndexOf((Instruction)arg));
                else if (arg is VariableDefinition) row.Add(((VariableDefinition)arg).Index);
                else if (arg is string) row.Add((string)arg);
                else if (arg is float) row.Add((double)(float)arg);
                else if (arg is int || arg is sbyte) row.Add(Convert.ToInt32(arg));
                else if (arg != null && op != "constrained.") throw new NotSupportedException(ins.ToString());
                body.Add(row);
            }
            methods.Add(key, body);
        }
        Console.WriteLine(methods.ToString());
    }
}
