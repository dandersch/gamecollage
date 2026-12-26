using System;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

class Instrument {
    static void Main(string[] args) {
        var original = ModuleDefinition.ReadModule(args[0]);
        var probe = ModuleDefinition.ReadModule(args[1]).GetType("Probe");
        var hooks = probe.Methods.Where(m => m.IsPublic).ToDictionary(m => m.Name, m => original.ImportReference(m));
        var menu = original.GetType(args[2]);
        var start = new MethodDefinition("Start", MethodAttributes.Private, original.TypeSystem.Void);
        menu.Methods.Add(start);
        var body = start.Body.GetILProcessor();
        body.Emit(OpCodes.Ldarg_0);
        body.Emit(OpCodes.Call, menu.Methods.Single(m => m.Name == args[3]));
        body.Emit(OpCodes.Ret);

        foreach (var type in args[5].Split(',').Select(original.GetType)) {
            foreach (var nested in type.NestedTypes) {
                foreach (var move in nested.Methods.Where(m => m.Name == "MoveNext")) {
                    var il = move.Body.GetILProcessor();
                    foreach (var ret in move.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToArray()) {
                        // Preserve branches to ret and the bool returned to Unity.
                        ret.OpCode = OpCodes.Dup;
                        var load = il.Create(OpCodes.Ldarg_0);
                        var call = il.Create(OpCodes.Call, hooks["Yield"]);
                        il.InsertAfter(ret, load);
                        il.InsertAfter(load, call);
                        il.InsertAfter(call, il.Create(OpCodes.Ret));
                    }
                }
            }
            foreach (var method in type.Methods.Where(m => m.HasBody)) {
                var il = method.Body.GetILProcessor();
                var first = method.Body.Instructions[0];
                if (type.FullName == args[4] && method.Name == "Start")
                    il.InsertBefore(first, il.Create(OpCodes.Call, hooks["Begin"]));
                if (method.Name == "Update") {
                    il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
                    il.InsertBefore(first, il.Create(OpCodes.Call, hooks["Enter"]));
                }
                if (method.Name == "OnCollisionEnter" || method.Name == "OnTriggerEnter") {
                    il.InsertBefore(first, il.Create(OpCodes.Ldarg_1));
                    il.InsertBefore(first, il.Create(OpCodes.Call, hooks[method.Name]));
                }
                foreach (var op in method.Body.Instructions) {
                    var call = op.Operand as MethodReference;
                    if (call == null) continue;
                    if (call.FullName == "System.Single UnityEngine.Input::GetAxis(System.String)")
                        op.Operand = hooks["GetAxis"];
                    if (call.FullName == "System.Void UnityEngine.Rigidbody::AddForce(UnityEngine.Vector3)") {
                        op.OpCode = OpCodes.Call;
                        op.Operand = hooks["Force"];
                    }
                    if (call.FullName == "System.Void UnityEngine.Rigidbody::AddForce(UnityEngine.Vector3,UnityEngine.ForceMode)") {
                        op.OpCode = OpCodes.Call;
                        op.Operand = hooks["Impulse"];
                    }
                }
            }
        }
        original.Write(Path.Combine(Path.GetDirectoryName(args[1]), Path.GetFileName(args[0])));
    }
}
