using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

class Instrument {
    static string Held(Instruction op) {
        var call = op.Operand as MethodReference;
        if (call == null || call.DeclaringType.FullName != "UnityEngine.InputSystem.Keyboard" || call.Name != "get_current" ||
            !(op.Next?.Operand is MethodReference key) || key.DeclaringType.FullName != call.DeclaringType.FullName ||
            !key.Name.StartsWith("get_") || !key.Name.EndsWith("Key") ||
            !(op.Next.Next?.Operand is MethodReference read) ||
            read.FullName != "System.Boolean UnityEngine.InputSystem.Controls.ButtonControl::get_isPressed()") return null;
        return key.Name.Substring(4);
    }

    static MethodDefinition Start(TypeDefinition type) {
        var start = type.Methods.SingleOrDefault(m => m.Name == "Start");
        if (start == null) {
            start = new MethodDefinition("Start", MethodAttributes.Private, type.Module.TypeSystem.Void);
            type.Methods.Add(start);
            start.Body.GetILProcessor().Emit(OpCodes.Ret);
        }
        return start;
    }

    // Only follow direct calls inside this assembly. A scene-loading UI
    // callback is a candidate for both entering play and warming a new run.
    static bool LoadsScene(MethodDefinition method, HashSet<MethodDefinition> seen) {
        if (!method.HasBody || !seen.Add(method)) return false;
        foreach (var op in method.Body.Instructions.Where(i => i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt)) {
            var call = (MethodReference)op.Operand;
            if (call.DeclaringType.FullName == "UnityEngine.SceneManagement.SceneManager" && call.Name == "LoadScene") return true;
            if (call is MethodDefinition local && LoadsScene(local, seen)) return true;
        }
        return false;
    }

    static string Axis(Instruction op) {
        if (op.Operand is MethodReference call && call.FullName == "System.Single UnityEngine.Input::GetAxis(System.String)" &&
            op.Previous?.OpCode == OpCodes.Ldstr) return (string)op.Previous.Operand;
        return null;
    }

    static bool VectorRead(Instruction op, string type, string name) {
        return op.OpCode == OpCodes.Callvirt && op.Operand is GenericInstanceMethod call &&
            call.DeclaringType.FullName == "UnityEngine.InputSystem." + type && call.Name == name &&
            call.Parameters.Count == 0 && call.GenericArguments.Count == 1 && call.GenericArguments[0].FullName == "UnityEngine.Vector2";
    }

    // A callback can cache movement for a later physics step. Only replay a
    // simple setter whose two fields are actually consumed by FixedUpdate.
    static MethodDefinition Consumer(MethodDefinition callback) {
        if (callback.Parameters.Count != 1 || callback.Parameters[0].ParameterType.FullName != "UnityEngine.InputSystem.InputValue" ||
            callback.ReturnType.FullName != "System.Void") return null;
        var ops = callback.Body.Instructions;
        if (ops.Count(i => i.OpCode == OpCodes.Ldarg_1) != 1 || !ops.Any(i => VectorRead(i, "InputValue", "Get") && i.Previous?.OpCode == OpCodes.Ldarg_1) ||
            ops.Any(i => i.OpCode.FlowControl != FlowControl.Next && i.OpCode != OpCodes.Ret && !VectorRead(i, "InputValue", "Get"))) return null;
        var writes = ops.Where(i => i.OpCode == OpCodes.Stfld).Select(i => i.Operand).Distinct().ToArray();
        if (writes.Length != 2 || ops.Any(i => i.OpCode == OpCodes.Stsfld)) return null;
        return callback.DeclaringType.Methods.SingleOrDefault(m => m.Name == "FixedUpdate" && m.HasBody && !m.IsStatic &&
            writes.All(f => m.Body.Instructions.Any(i => i.OpCode == OpCodes.Ldfld && i.Operand == f)));
    }

    static MethodDefinition Discover(ModuleDefinition original, Dictionary<string, MethodReference> hooks) {
        var methods = original.GetTypes().Where(t => t.BaseType?.FullName == "UnityEngine.MonoBehaviour")
            .SelectMany(t => t.Methods).Where(m => !m.IsStatic && m.HasBody).ToArray();
        var loops = methods.Where(m => m.Name == "FixedUpdate" || m.Name == "Update").ToArray();
        var axes = loops.Where(m => {
            var names = m.Body.Instructions.Select(Axis).Where(n => n != null).ToArray();
            return names.Contains("Horizontal") && names.Contains("Vertical") && !names.Any(n => n.StartsWith("Mouse "));
        }).ToArray();
        var events = methods.Where(m => Consumer(m) != null).ToArray();
        var actions = loops.Where(m => m.Body.Instructions.Any(i => VectorRead(i, "InputAction", "ReadValue"))).ToArray();
        var reads = methods.SelectMany(m => m.Body.Instructions.Select(i => new {Method=m, Key=Held(i)}))
            .Where(r => r.Key != null).ToArray();
        var pairs = reads.Where(r => r.Method.Name == "FixedUpdate").GroupBy(r => r.Method).ToArray();
        int count = axes.Length + events.Length + actions.Length + pairs.Length;
        if (count == 0) return null;
        if (count != 1) throw new InvalidDataException("Ambiguous movement readers in " + original.Name);
        if (pairs.Length == 0) {
            var input = axes.Concat(events).Concat(actions).Single();
            var mode = axes.Length > 0 ? "axes" : events.Length > 0 ? "callback" : "action";
            var loop = mode == "callback" ? Consumer(input) : input;
            if (mode != "axes") {
                var vectors = input.Body.Instructions.Where(i => VectorRead(i, "InputValue", "Get") || VectorRead(i, "InputAction", "ReadValue")).ToArray();
                if (vectors.Length != 1) throw new InvalidDataException("Ambiguous vector input in " + input.FullName);
                var read = vectors[0];
                read.OpCode = OpCodes.Call;
                read.Operand = hooks["Movement"];
            }
            if (mode == "callback") {
                var il = loop.Body.GetILProcessor();
                var first = loop.Body.Instructions[0];
                il.InsertBefore(first, il.Create(OpCodes.Ldarg_0));
                il.InsertBefore(first, il.Create(OpCodes.Ldnull)); // Movement ignores the original InputValue
                il.InsertBefore(first, il.Create(OpCodes.Call, input));
            }
            if (mode == "action") {
                var type = input.DeclaringType;
                var pressed = type.Methods.Where(m => m.HasBody).SelectMany(m => m.Body.Instructions)
                    .Where(i => i.Operand is MethodReference call && call.FullName == "System.Boolean UnityEngine.InputSystem.InputAction::IsPressed()" &&
                        i.Previous?.OpCode == OpCodes.Ldfld).ToArray();
                if (pressed.Length > 0 && pressed.Select(i => i.Previous.Operand).Distinct().Count() == 1) {
                    foreach (var op in pressed) {
                        op.OpCode = OpCodes.Call;
                        op.Operand = hooks["Button"];
                    }
                }
                // Headless players can lack a keyboard. Pulse the gate even
                // when its normal hardware-presence check would fail.
                foreach (var m in type.Methods.Where(m => m.IsStatic && m.HasBody && m.Parameters.Count == 0 &&
                        m.ReturnType.FullName == "System.Boolean" && m.Body.Instructions.Any(i => i.Operand is MethodReference c &&
                        c.DeclaringType.FullName == "UnityEngine.InputSystem.Keyboard" && c.Name == "get_anyKey"))) {
                    var il = m.Body.GetILProcessor();
                    var first = m.Body.Instructions[0];
                    il.InsertBefore(first, il.Create(OpCodes.Call, hooks["Pulse"]));
                    il.InsertBefore(first, il.Create(OpCodes.Brfalse, first));
                    il.InsertBefore(first, il.Create(OpCodes.Ldc_I4_1));
                    il.InsertBefore(first, il.Create(OpCodes.Ret));
                }
            }
            File.WriteAllLines("movement", new[] {original.Name, mode, input.FullName});
            return input;
        }
        var gates = reads.Where(r => r.Method.Name == "Update").Select(r => r.Key).Distinct().ToArray();
        if (pairs.Length != 1 || pairs[0].Select(r => r.Key).Distinct().Count() != 2 || gates.Length > 1 ||
            reads.Any(r => r.Method.Name != "FixedUpdate" && r.Method.Name != "Update"))
            throw new InvalidDataException("Expected a single pair of held keys in FixedUpdate and at most one launch key in Update");
        var keys = pairs[0].Select(r => r.Key).Distinct().ToArray();
        if (keys.Intersect(gates).Any()) throw new InvalidDataException("Ambiguous launch key");
        if (keys.Any(k => k.Length != 4 || k[0] < 'a' || k[0] > 'z'))
            throw new InvalidDataException("Steering needs two letter keys");
        // Assign input bits in read order. Motion calibration will determine
        // which actually moves left on screen.
        hooks[keys[0]] = hooks["Negative"];
        hooks[keys[1]] = hooks["Positive"];
        foreach (var key in gates) hooks[key] = hooks["Launch"];
        var callbacks = methods.SelectMany(m => m.Body.Instructions)
            .Where(i => i.OpCode == OpCodes.Ldftn && i.Next?.Operand is MethodReference ctor &&
                ctor.DeclaringType.FullName == "UnityEngine.Events.UnityAction")
            .Select(i => i.Operand).OfType<MethodDefinition>().Distinct()
            .Where(m => !m.IsStatic && m.Parameters.Count == 0 && LoadsScene(m, new HashSet<MethodDefinition>())).ToArray();
        if (callbacks.Length > 1) throw new InvalidDataException("Ambiguous scene-loading callbacks");
        if (callbacks.Length == 1) {
            var callback = callbacks[0];
            var menu = Start(callback.DeclaringType);
            menu.Body = new MethodBody(menu);
            var il = menu.Body.GetILProcessor();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldftn, callback);
            il.Emit(OpCodes.Newobj, original.ImportReference(typeof(Action).GetConstructors().Single()));
            il.Emit(OpCodes.Call, hooks["Enter"]);
            il.Emit(OpCodes.Ret);
        }
        var reader = pairs[0].Key;
        File.WriteAllLines("movement", new[] {original.Name, "keyboard", reader.FullName}
            .Concat(keys.Concat(gates).Select(k => k.Substring(0, k.Length-3))));
        return reader;
    }

    // Find literal movement axes throughout the assembly, leaving mouse
    // axes and unrelated controls alone. Pass the reading component instead
    // of the literal so the probe can discover the controlled body at runtime.
    static void NativeInputs(ModuleDefinition original, Dictionary<string, MethodReference> hooks, MethodDefinition reader) {
        var files = new Dictionary<string, string> {
            {"System.Boolean System.IO.File::Exists(System.String)", "FileExists"},
            {"System.String System.IO.File::ReadAllText(System.String)", "ReadText"},
            {"System.Void System.IO.File::WriteAllText(System.String,System.String)", "WriteText"},
            {"System.Void System.IO.File::Move(System.String,System.String)", "MoveFile"},
            {"System.Void System.IO.File::Replace(System.String,System.String,System.String)", "ReplaceFile"},
            {"System.IO.DirectoryInfo System.IO.Directory::CreateDirectory(System.String)", "CreateDir"}
        };
        foreach (var type in original.GetTypes()) {
            foreach (var method in type.Methods.Where(m => m.HasBody)) {
                var il = method.Body.GetILProcessor();
                foreach (var op in method.Body.Instructions.ToArray()) {
                    var call = op.Operand as MethodReference;
                    if (call == null) continue;
                    if (reader != null && op.OpCode == OpCodes.Call && files.TryGetValue(call.FullName, out var file) &&
                        (file != "CreateDir" || op.Next?.OpCode == OpCodes.Pop)) {
                        op.Operand = hooks[file];
                        continue;
                    }
                    if (reader != null && call.FullName == "System.Void UnityEngine.SceneManagement.SceneManager::LoadScene(System.Int32)") {
                        op.Operand = hooks["LoadLevel"];
                        continue;
                    }
                    if (reader != null && call.FullName == "System.Void UnityEngine.Object::Destroy(UnityEngine.Object)") {
                        op.Operand = hooks["DestroyObject"];
                        continue;
                    }
                    if (reader != null && call.FullName == "System.Void UnityEngine.AudioSource::PlayClipAtPoint(UnityEngine.AudioClip,UnityEngine.Vector3,System.Single)") {
                        op.Operand = hooks["PointShot"];
                        continue;
                    }
                    // Unity throws on instanced draws with a null graphics
                    // device. Preserve argument evaluation and the real draw
                    // in the graphical player, even on the same call path.
                    if (reader != null && call.DeclaringType.FullName == "UnityEngine.Graphics" &&
                        call.Name == "RenderMeshInstanced" && !call.HasThis && call.ReturnType.FullName == "System.Void") {
                        var draw = il.Create(OpCodes.Call, call);
                        var next = op.Next;
                        op.Operand = hooks["Rendering"];
                        il.InsertBefore(next, il.Create(OpCodes.Brtrue, draw));
                        foreach (var arg in call.Parameters) il.InsertBefore(next, il.Create(OpCodes.Pop));
                        il.InsertBefore(next, il.Create(OpCodes.Br, next));
                        il.InsertBefore(next, draw);
                        continue;
                    }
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
                    var name = Held(op);
                    if (name != null && !method.IsStatic && type.BaseType?.FullName == "UnityEngine.MonoBehaviour") {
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
                    if ((reader != null && method != reader) || method.IsStatic || type.BaseType?.FullName != "UnityEngine.MonoBehaviour") continue;
                    var axis = Axis(op);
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
        var probe = ModuleDefinition.ReadModule(args[1]).GetType("Probe");
        ModuleDefinition original = null;
        Dictionary<string, MethodReference> hooks = null;
        MethodDefinition begin, reader = null;
        bool discover = args[0] == "--discover";
        var files = discover ? args.Skip(2) : new[] {args[0]};
        foreach (var file in files) {
            var module = ModuleDefinition.ReadModule(file, new ReaderParameters {InMemory=discover});
            var imports = probe.Methods.Where(m => m.IsPublic).ToDictionary(m => m.Name, m => module.ImportReference(m));
            if (discover) {
                var found = Discover(module, imports);
                if (found == null) continue;
                if (reader != null) throw new InvalidDataException("Multiple assemblies consume movement input");
                reader = found;
            }
            original = module;
            hooks = imports;
        }
        if (discover) {
            if (reader == null) throw new InvalidDataException("No supported movement reader");
            begin = Start(reader.DeclaringType);
        } else {
            var menu = original.GetType(args[2]);
            var start = Start(menu);
            start.Body = new MethodBody(start);
            var body = start.Body.GetILProcessor();
            body.Emit(OpCodes.Ldarg_0);
            body.Emit(OpCodes.Call, menu.Methods.Single(m => m.Name == args[3]));
            body.Emit(OpCodes.Ret);
            begin = original.GetType(args[4]).Methods.Single(m => m.Name == "Start");
        }
        var init = begin.Body.GetILProcessor();
        var entry = begin.Body.Instructions[0];
        init.InsertBefore(entry, Instruction.Create(OpCodes.Call, hooks["Begin"]));
        if (discover && hooks.ContainsKey("Watch")) {
            init.InsertBefore(entry, Instruction.Create(OpCodes.Ldarg_0));
            init.InsertBefore(entry, Instruction.Create(OpCodes.Call, hooks["Watch"]));
        }
        var output = Path.Combine(Path.GetDirectoryName(args[1]), Path.GetFileName(original.FileName));
        if (hooks.ContainsKey("SetAxes")) {
            NativeInputs(original, hooks, reader);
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
