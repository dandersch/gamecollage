using System;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

class Instrument {
    // Find literal movement axes throughout the assembly, leaving mouse
    // axes and unrelated controls alone. Pass the reading component instead
    // of the literal so the probe can discover the controlled body at runtime.
    static void NativeInputs(ModuleDefinition original, System.Collections.Generic.Dictionary<string, MethodReference> hooks) {
        foreach (var type in original.GetTypes()) {
            foreach (var method in type.Methods.Where(m => m.HasBody)) {
                var il = method.Body.GetILProcessor();
                foreach (var op in method.Body.Instructions.ToArray()) {
                    var call = op.Operand as MethodReference;
                    if (call == null) continue;
                    // Action maps expose a held button through its InputAction field.
                    if (call.FullName == "System.Boolean UnityEngine.InputSystem.InputAction::IsPressed()" &&
                        op.Previous?.Operand is FieldReference field && hooks.ContainsKey("Pressed_" + field.Name)) {
                        op.OpCode = OpCodes.Call;
                        op.Operand = hooks["Pressed_" + field.Name];
                        continue;
                    }
                    // Keep the game's clip selection and volume calculation.
                    // Forward both overloads without starting a mixer thread.
                    if (call.DeclaringType.FullName == "UnityEngine.AudioSource" && call.Name == "PlayOneShot") {
                        op.OpCode = OpCodes.Call;
                        op.Operand = hooks[call.Parameters.Count == 1 ? "OneShot" : "ScaledShot"];
                        continue;
                    }
                    // The new Input System compiles Keyboard.current.<key>.isPressed
                    // to three calls. Keep the first instruction as a branch target.
                    if (call.DeclaringType.FullName == "UnityEngine.InputSystem.Keyboard" && call.Name == "get_current" &&
                        op.Next?.Operand is MethodReference key && op.Next.Next?.Operand is MethodReference read &&
                        key.DeclaringType.FullName == call.DeclaringType.FullName && key.Name.StartsWith("get_") &&
                        read.DeclaringType.FullName == "UnityEngine.InputSystem.Controls.ButtonControl" &&
                        read.Name == "get_isPressed" && !method.IsStatic && type.BaseType?.FullName == "UnityEngine.MonoBehaviour") {
                        var name = key.Name.Substring(4);
                        if (!hooks.ContainsKey(name)) continue;
                        op.OpCode = OpCodes.Ldarg_0;
                        op.Operand = null;
                        op.Next.OpCode = OpCodes.Nop;
                        op.Next.Operand = null;
                        op.Next.Next.OpCode = OpCodes.Call;
                        op.Next.Next.Operand = hooks[name];
                        Console.WriteLine("{0}: {1}", method.FullName, name);
                    }
                    if (call.DeclaringType.FullName == "UnityEngine.Object" && call.Name == "Instantiate" &&
                        call is GenericInstanceMethod && ((GenericInstanceMethod)call).GenericArguments[0].FullName == "UnityEngine.GameObject") {
                        var copy = il.Create(OpCodes.Dup);
                        il.InsertAfter(op, copy);
                        il.InsertAfter(copy, il.Create(OpCodes.Call, hooks["Spawn"]));
                    }
                    if (call.FullName != "System.Single UnityEngine.Input::GetAxis(System.String)" ||
                        op.Previous.OpCode != OpCodes.Ldstr || method.IsStatic || type.BaseType?.FullName != "UnityEngine.MonoBehaviour") continue;
                    var axis = (string)op.Previous.Operand;
                    if (axis != "Horizontal" && axis != "Vertical") continue;
                    op.Previous.OpCode = OpCodes.Ldarg_0;
                    op.Previous.Operand = null;
                    op.Operand = hooks[axis];
                    Console.WriteLine("{0}: {1}", method.FullName, axis);
                }
            }
        }
    }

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
        var output = Path.Combine(Path.GetDirectoryName(args[1]), Path.GetFileName(args[0]));
        if (hooks.ContainsKey("SetAxes")) {
            NativeInputs(original, hooks);
            original.Write(output);
            return;
        }
        foreach (var end in args.Skip(7)) {
            var split = end.LastIndexOf('.');
            var method = original.GetType(end.Substring(0, split)).Methods.Single(m => m.Name == end.Substring(split+1));
            var il = method.Body.GetILProcessor();
            var first = method.Body.Instructions[0];
            il.InsertBefore(first, il.Create(OpCodes.Ldstr, end));
            il.InsertBefore(first, il.Create(OpCodes.Call, hooks["End"]));
        }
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
        original.Write(output);
    }
}
