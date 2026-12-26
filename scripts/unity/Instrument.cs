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
        var start = menu.Methods.SingleOrDefault(m => m.Name == "Start");
        if (start == null) {
            start = new MethodDefinition("Start", MethodAttributes.Private, original.TypeSystem.Void);
            menu.Methods.Add(start);
        } else start.Body.Instructions.Clear();
        var body = start.Body.GetILProcessor();
        body.Emit(OpCodes.Ldarg_0);
        body.Emit(OpCodes.Call, menu.Methods.Single(m => m.Name == args[3]));
        body.Emit(OpCodes.Ret);

        var begin = original.GetType(args[4]).Methods.Single(m => m.Name == "Start");
        begin.Body.GetILProcessor().InsertBefore(begin.Body.Instructions[0], Instruction.Create(OpCodes.Call, hooks["Begin"]));
        foreach (var end in args.Skip(7)) {
            var split = end.LastIndexOf('.');
            var method = original.GetType(end.Substring(0, split)).Methods.Single(m => m.Name == end.Substring(split+1));
            var il = method.Body.GetILProcessor();
            var first = method.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldstr, end));
            il.InsertBefore(first, il.Create(OpCodes.Call, hooks["End"]));
        }
        foreach (var type in args[5].Split(',').Select(original.GetType)) {
            // Native lifting needs only the input seam. Keep forces and
            // callbacks intact, including their original call conventions.
            if (hooks.ContainsKey("SetAxes")) {
                foreach (var op in type.Methods.Where(m => m.HasBody).SelectMany(m => m.Body.Instructions))
                    if ((op.Operand as MethodReference)?.FullName == "System.Single UnityEngine.Input::GetAxis(System.String)")
                        op.Operand = hooks["GetAxis"];
                continue;
            }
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
                bool fixedStep = args[6].Length != 0;
                if (fixedStep ? type.FullName == args[6] && method.Name == "FixedUpdate" : method.Name == "Update") {
                    il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
                    il.InsertBefore(first, il.Create(OpCodes.Call, hooks[fixedStep ? "Fixed" : "Enter"]));
                }
                if (method.Name == "OnCollisionEnter" || method.Name == "OnTriggerEnter") {
                    il.InsertBefore(first, il.Create(OpCodes.Ldarg_1));
                    il.InsertBefore(first, il.Create(OpCodes.Call, hooks[method.Name]));
                }
                foreach (var op in method.Body.Instructions) {
                    var call = op.Operand as MethodReference;
                    if (call == null) continue;
                    if (call.FullName == "System.Boolean UnityEngine.Input::GetKey(UnityEngine.KeyCode)")
                        op.Operand = hooks["GetKey"];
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
