/* 自检 pages/detectors.js 里三个 wasm 探针：wasmGc、wasmTailCalls、wasmJspi。
   每一项都成对验证：正确字节下探针返回 true，故意写坏的变体下返回 false。
   只依赖 node 内置模块，运行方式：node scripts/test-detectors-wasm.mjs

   detectors.js 是给 <script src> 用的普通脚本，没有 export。
   这里读源码后包进 Function 取出 setup，避免改动被测文件。 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createContext, runInContext } from "node:vm";
import { spawnSync } from "node:child_process";

// node 默认关闭 JSPI，WebAssembly.promising 不存在。带 --experimental-wasm-jspi 重跑自身，
// 这样直接 `node scripts/test-detectors-wasm.mjs` 就能覆盖正向用例。
const JSPI_FLAG = "--experimental-wasm-jspi";
if (typeof WebAssembly.promising !== "function" && !process.execArgv.includes(JSPI_FLAG)) {
  const replayed = spawnSync(process.execPath, [JSPI_FLAG, ...process.argv.slice(1)], { stdio: "inherit" });
  process.exit(replayed.status === null ? 1 : replayed.status);
}

const here = dirname(fileURLToPath(import.meta.url));
const detectorsPath = join(here, "..", "pages", "detectors.js");
const source = readFileSync(detectorsPath, "utf8");

function loadSetup(code, sandbox) {
  const context = createContext(sandbox);
  runInContext(`${code}\nglobalThis.__setup = setup;`, context);
  return () => context.__setup();
}

function runProbe(code, overrides) {
  const sandbox = { WebAssembly, Uint8Array, Object, console };
  Object.assign(sandbox, overrides || {});
  return loadSetup(code, sandbox)();
}

const failures = [];
let checked = 0;
let skipped = 0;
function check(label, actual, expected) {
  checked += 1;
  const pass = actual === expected;
  if (!pass) failures.push(`${label}: expected ${expected}, got ${actual}`);
  console.log(`${pass ? "ok  " : "FAIL"}  ${label} -> ${actual}`);
}
// 跳过说的是「这个环境测不了这一项」，不是「这一项通过」。计数留到最后判：
// 一项都没执行时本轮没有得出任何结论，退出码必须是 1。
function skip(label, reason) {
  skipped += 1;
  console.log(`skip  ${label}：${reason}`);
}

// 每个探针：正确字节、写坏的变体字节、以及变体应触发的探针名。
const bytes = {
  wasmGc: {
    good: "[0,97,115,109,1,0,0,0,1,3,1,95,0]",
    bad: "[0,97,115,109,1,0,0,0,1,4,1,95,0,0]"
  },
  wasmTailCalls: {
    good: "[0,97,115,109,1,0,0,0,1,5,1,96,0,1,127,3,2,1,0,10,6,1,4,0,18,0,11]",
    bad: "[0,97,115,109,1,0,0,0,1,5,1,96,0,1,127,3,2,1,0,10,7,1,5,0,18,64,0,11]"
  }
};

for (const [name, pair] of Object.entries(bytes)) {
  if (!source.includes(pair.good)) {
    failures.push(`${name}: 源码里找不到预期字节 ${pair.good}`);
    console.log(`FAIL  ${name} 字节未在源码中出现`);
    continue;
  }
  check(`${name} (正确字节)`, runProbe(source)[name], true);
  const corrupted = source.replace(pair.good, pair.bad);
  check(`${name} (写坏的变体)`, runProbe(corrupted)[name], false);
}

// wasmJspi 不看字节，看 API 表面。负例用去掉其中一个成员的普通对象：
// 这三个属性在真实引擎上是不可枚举的，不能用展开或 Object.create 复制。
function jspiSurface(omit) {
  const surface = {};
  if (omit !== "promising") surface.promising = WebAssembly.promising;
  if (omit !== "Suspending") surface.Suspending = WebAssembly.Suspending;
  if (omit !== "SuspendError") surface.SuspendError = WebAssembly.SuspendError;
  return surface;
}

check("wasmJspi (API 齐全)", runProbe(source).wasmJspi, true);
check("wasmJspi (缺 promising)", runProbe(source, { WebAssembly: jspiSurface("promising") }).wasmJspi, false);
check("wasmJspi (缺 Suspending)", runProbe(source, { WebAssembly: jspiSurface("Suspending") }).wasmJspi, false);
check("wasmJspi (缺 SuspendError)", runProbe(source, { WebAssembly: jspiSurface("SuspendError") }).wasmJspi, false);

// wasmMemory64 没有可用的反证引擎：本机的 node 与 Chrome 都接受 flag 0x04。
// 这里只钉住「正确字节在当前引擎上通过」，不假装证明了负例。
skip("wasmMemory64 (写坏的变体)", "本环境没有不支持 memory64 的引擎");
check("wasmMemory64 (正确字节)", runProbe(source).wasmMemory64, true);

// 一行 skip 说明某一项测不了，一轮全是 skip 说明这一轮什么都没测。
// 退出码必须把这两种情况分开：没有执行过任何一项时不算通过。
if (checked === 0) {
  console.error(`\n${skipped} 项全部被跳过，没有任何一项执行过：这次运行不能算通过。`);
  process.exit(1);
}

if (failures.length) {
  console.error(`\n${failures.length} 项失败：`);
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log(`\n全部通过（${checked} 项检查，${skipped} 项跳过）`);
