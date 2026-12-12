import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { packFiles } from "./blocks.mjs";

test("a shifted pack reuses blocks and fetch reconstructs both files exactly", async t => {
  const dir = mkdtempSync(join(tmpdir(), "collage-"));
  t.after(() => rmSync(dir, { recursive: true }));
  // Include both repeated chunks and non-repeating binary data.
  const body = Buffer.alloc(6 << 20);
  let seed = 7;
  for (let i = 0; i < 5 << 20; i++) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    body[i] = seed >>> 24;
  }
  const shifted = Buffer.concat([Buffer.from("different directory"), body, Buffer.from("tail")]);
  const a = join(dir, "a.pck"), b = join(dir, "b.wasm");
  writeFileSync(a, body);
  writeFileSync(b, shifted);
  const files = packFiles([a, b], join(dir, "blocks"));
  const left = files.get(a), right = files.get(b);
  const common = Object.keys(left.parts).filter(id => right.parts[id]);
  assert.ok(common.length && common.length < Object.keys(left.parts).length);

  const window = {
    fetch: async path => path.startsWith("../blocks/")
      ? new Response(readFileSync(join(dir, path.slice(3)))) : new Response("other"),
  };
  runInNewContext(readFileSync(new URL("../../web/slices/blocks.js", import.meta.url), "utf8"), {
    window, location: new URL("https://example.test/game/?id=test"), URL, Response, DecompressionStream,
  });
  window.installArchive({ "a.pck": left, "b.wasm": right });
  const first = await window.fetch("a.pck");
  assert.ok(Buffer.from(await first.arrayBuffer()).equals(body));
  assert.equal(window.archiveLoaded, left.bytes);
  const second = await window.fetch("./b.wasm");
  assert.equal(second.headers.get("content-type"), "application/wasm");
  assert.ok(Buffer.from(await second.arrayBuffer()).equals(shifted));
  assert.equal(await (await window.fetch("elsewhere")).text(), "other");
  assert.equal(window.archiveLoaded, left.bytes + right.bytes);
});
