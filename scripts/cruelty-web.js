// The Windows-only Steam achievement plugin otherwise aborts game manager
// initialization before it sets up audio and player controls.
const enc = new TextEncoder();
engine.preloadFile(
  enc.encode('[remap]\npath="res://no_achievements.gd"\n'),
  "addons/godotsteam/godotsteam.gdns.remap",
);
engine.preloadFile(
  enc.encode(`extends Reference
func steamInit():
    return false
func setAchievement(_id):
    return false
func storeStats():
    return false
`),
  "no_achievements.gd",
);

// The desktop game tries to capture the pointer before the first gesture.
const canvas = document.getElementById("canvas");
canvas.addEventListener("click", () => {
  if (!document.pointerLockElement) canvas.requestPointerLock();
});
