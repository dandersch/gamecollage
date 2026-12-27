"""Run the actual rewritten assembly without a game installation."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


class DiscoveryTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('mcs') and shutil.which('mono'), 'requires Mono')
    def test_discover_menu_and_controls(self):
        from capture import CECIL, SRC
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'out').mkdir()
            (root / 'Probe.cs').write_text('''
                using System;
                public static class Probe {
                    public static void SetAxes() {}
                    public static void Begin() { Console.Write("begin "); }
                    public static void Enter(Action action) { action(); }
                    public static bool Negative(object o) { return false; }
                    public static bool Positive(object o) { return true; }
                    public static bool Launch(object o) { return true; }
                }''')
            (root / 'sample.cs').write_text('''
                using System;
                using UnityEngine.InputSystem;
                namespace UnityEngine {
                    public class MonoBehaviour {}
                    namespace Events { public delegate void UnityAction(); }
                    namespace SceneManagement {
                        public class SceneManager { public static void LoadScene() { Console.Write("scene "); } }
                    }
                    namespace InputSystem {
                        namespace Controls { public class ButtonControl { public bool isPressed => false; } }
                        public class Keyboard {
                            public static Keyboard current => null;
                            public Controls.ButtonControl jKey => null;
                            public Controls.ButtonControl lKey => null;
                            public Controls.ButtonControl fKey => null;
                        }
                    }
                }
                class Menu : UnityEngine.MonoBehaviour {
                    public void Start() { Listen(Go); }
                    void Listen(UnityEngine.Events.UnityAction a) {}
                    void Go() { Load(); }
                    void Load() { UnityEngine.SceneManagement.SceneManager.LoadScene(); }
                }
                class Driver : UnityEngine.MonoBehaviour {
                    void Start() { Console.Write("ready "); }
                    void FixedUpdate() {
                        if (Keyboard.current.jKey.isPressed) Console.Write("j");
                        if (Keyboard.current.lKey.isPressed) Console.Write("l");
                        #if AMBIGUOUS
                        if (Keyboard.current.fKey.isPressed) Console.Write("f");
                        #endif
                    }
                    void Update() { if (Keyboard.current.fKey.isPressed) Console.Write("f"); }
                    static void Main() {
                        new Menu().Start();
                        var d = new Driver(); d.Start(); d.FixedUpdate(); d.Update();
                    }
                }''')
            subprocess.run(['mcs', f'-r:{CECIL}', '-out:instrument.exe', SRC / 'Instrument.cs'], cwd=root, check=True)
            subprocess.run(['mcs', '-target:library', '-out:out/Probe.dll', 'Probe.cs'], cwd=root, check=True)
            subprocess.run(['mcs', 'sample.cs'], cwd=root, check=True)
            command = ['mono', 'instrument.exe', '--discover', 'out/Probe.dll', 'sample.exe']
            subprocess.run(command, cwd=root, check=True, capture_output=True)
            self.assertEqual((root / 'movement').read_text().splitlines(),
                             ['sample.exe', 'keyboard', 'System.Void Driver::FixedUpdate()', 'j', 'l', 'f'])
            self.assertEqual(subprocess.check_output(['mono', 'out/sample.exe'], cwd=root), b'scene begin ready lf')
            subprocess.run(['mcs', '-define:AMBIGUOUS', 'sample.cs'], cwd=root, check=True)
            failed = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('single pair of held keys', failed.stderr)

    @unittest.skipUnless(shutil.which('mcs') and shutil.which('mono'), 'requires Mono')
    def test_discover_movement_across_assemblies(self):
        from capture import CECIL, SRC
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'out').mkdir()
            (root / 'Probe.cs').write_text('''
                namespace UnityEngine {
                    public class Object { public static void Destroy(Object target) { throw new System.Exception(); } }
                    public class MonoBehaviour : Object {}
                    namespace SceneManagement {
                        public class SceneManager { public static void LoadScene(int level) { throw new System.Exception(); } }
                    }
                    public struct Vector2 { public float x, y; }
                    public class Input { public static float GetAxis(string name) => 7; }
                    namespace InputSystem {
                        public class InputValue { public T Get<T>() => default(T); }
                        public class InputAction {
                            public T ReadValue<T>() => default(T);
                            public bool IsPressed() => false;
                        }
                    }
                }
                public static class Probe {
                    static UnityEngine.Object reader;
                    static string saved;
                    public static void WriteText(string path, string value) { saved = value; }
                    public static string ReadText(string path) { return saved; }
                    public static System.IO.DirectoryInfo CreateDir(string path) { return null; }
                    public static void Begin() { reader = null; }
                    public static void Watch(UnityEngine.Object component) { reader = component; }
                    public static void DestroyObject(UnityEngine.Object obj) { if (obj == reader) System.Console.Write(" end"); }
                    public static void LoadLevel(int level) { System.Console.Write(" level " + level); }
                    public static void SetAxes() {}
                    public static float Horizontal(object o) => -2;
                    public static float Vertical(object o) => 3;
                    public static UnityEngine.Vector2 Movement(object o) => new UnityEngine.Vector2 { x=-2, y=3 };
                    public static bool Button(object o) => true;
                }''')
            (root / 'game.cs').write_text('''
                using UnityEngine;
                using UnityEngine.InputSystem;
                class Behaviour : MonoBehaviour {
                    #if CAMERA
                    void Update() { Input.GetAxis("Mouse X"); Input.GetAxis("Horizontal"); Input.GetAxis("Vertical"); }
                    #else
                    float x, y;
                    #if CALLBACK
                    void Receive(InputValue v) { var pair = v.Get<Vector2>(); x = pair.x; y = pair.y; }
                    void FixedUpdate() { System.Console.Write(x + "," + y); }
                    #elif ACTION
                    InputAction axis = new InputAction(), fire = new InputAction();
                    void FixedUpdate() {
                        var pair = axis.ReadValue<Vector2>();
                        if (fire.IsPressed()) System.Console.Write(pair.x + "," + pair.y);
                    }
                    #else
                    void FixedUpdate() {
                        x = Input.GetAxis("Horizontal"); y = Input.GetAxis("Vertical");
                        System.Console.Write(x + "," + y);
                    }
                    #endif
                    void Start() {}
                    static void Main() {
                        var player = new Behaviour();
                        player.Start(); player.FixedUpdate();
                        Object.Destroy(new Behaviour()); Object.Destroy(player);
                        UnityEngine.SceneManagement.SceneManager.LoadScene(3);
                        System.IO.Directory.CreateDirectory("virtual");
                        System.IO.File.WriteAllText("virtual/score", "42");
                        System.Console.Write(" " + System.IO.File.ReadAllText("virtual/score"));
                        System.Console.Write(" " + System.IO.Directory.CreateDirectory("actual").Name);
                    }
                    #endif
                }''')
            subprocess.run(['mcs', f'-r:{CECIL}', '-out:instrument.exe', SRC / 'Instrument.cs'], cwd=root, check=True)
            subprocess.run(['mcs', '-target:library', '-out:out/Probe.dll', 'Probe.cs'], cwd=root, check=True)
            build = ['mcs', '-r:out/Probe.dll', 'game.cs']
            subprocess.run([*build, '-target:library', '-define:CAMERA', '-out:Other.dll'], cwd=root, check=True)
            command = ['mono', 'instrument.exe', '--discover', 'out/Probe.dll', 'Other.dll', 'Pilot.exe']
            for mode in ('axes', 'callback', 'action'):
                with self.subTest(mode=mode):
                    subprocess.run([*build, '-define:' + mode.upper(), '-out:Pilot.exe'], cwd=root, check=True, capture_output=True)
                    subprocess.run(command, cwd=root, check=True, capture_output=True)
                    self.assertEqual((root / 'movement').read_text().splitlines()[:2], ['Pilot.exe', mode])
                    self.assertEqual(subprocess.check_output(['mono', 'out/Pilot.exe'], cwd=root), b'-2,3 end level 3 42 actual')
                    self.assertFalse((root / 'virtual').exists())
            subprocess.run([*build, '-target:library', '-out:Other.dll'], cwd=root, check=True)
            failed = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('Multiple assemblies', failed.stderr)
