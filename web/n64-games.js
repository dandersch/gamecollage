// Each entry becomes a separate resident emulator. ROMs stay in ignored web/games/.
// Example: { id: "n64-mario", title: "Super Mario 64", rom: "/games/n64/mario.z64" }
// Optional state: "/presets/n64/mario.state" (same ROM and pinned core required).
window.N64_GAMES = [
  {
    id: "n64-mario",
    title: "Super Mario 64",
    rom: "/games/n64/super-mario-64-usa.z64",
  },
];
