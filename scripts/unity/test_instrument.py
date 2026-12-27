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
            command = ['mono', 'instrument.exe', 'sample.exe', 'out/Probe.dll']
            subprocess.run(command, cwd=root, check=True, capture_output=True)
            self.assertEqual((root / 'keys').read_text().splitlines(), ['j', 'l', 'f'])
            self.assertEqual(subprocess.check_output(['mono', 'out/sample.exe'], cwd=root), b'scene begin ready lf')
            subprocess.run(['mcs', '-define:AMBIGUOUS', 'sample.cs'], cwd=root, check=True)
            failed = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn('single pair of held keys', failed.stderr)
