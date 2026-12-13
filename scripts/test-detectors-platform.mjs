/* 自检 pages/detectors.js 里一批「容器不存在也应当记 false」的探针：
   scrollTimeline、trustedTypes、urlPattern、navigationApi、webTransport 五项，
   以及 intlSupportedValuesOf、structuredClone、weakRef、bigintSqrt、atomPause。
   按 index.html 的 Methodology 第 3 条，容器对象本身不存在是实测结果，记 false 而不是 null；
   这些项曾用 guarded 的 sentinel 分支记录 null，导致 matcher.js 跳过它们，
   或者在 sentinel 里直接判被测能力本身，能力缺失时也记 null。这里覆盖它们的三条路径。
   还有 19 项曾用 hasGlobal 探 globalThis 再判能力，在没有 globalThis 的宿主里一律记 null；
   最后一组用例删掉 globalThis 并移除这 19 项能力，断言它们全部为 false。
   最后一项读 pages/catalog.json，核对每个 probe 的 detector 是不是 detectors.js
   实际注册的名字（ok、guarded、guardedFeature 三种调用都算），两个方向都查。
   只依赖 node 内置模块，运行方式：node scripts/test-detectors-platform.mjs

   detectors.js 是给 <script src> 用的普通脚本，没有 export。
   这里读源码后包进 vm 上下文取出 setup，避免改动被测文件。 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createContext, runInContext } from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const detectorsPath = join(here, "..", "pages", "detectors.js");
const source = readFileSync(detectorsPath, "utf8");

// 探针名与它判定的全局名不同，所以逐个写明。
const probes = [
  ["scrollTimeline", "ScrollTimeline", function ScrollTimeline() {}],
  ["trustedTypes", "trustedTypes", {}],
  ["urlPattern", "URLPattern", function URLPattern() {}],
  ["navigationApi", "Navigation", function Navigation() {}],
  ["webTransport", "WebTransport", function WebTransport() {}]
];

function runSetup(globals, prelude) {
  const context = createContext(globals || {});
  if (prelude) runInContext(prelude, context);
  // 用裸赋值而不是 globalThis.__setup：下面的用例会删掉 globalThis 本身。
  runInContext(`${source}\n__setup = setup;`, context);
  return context.__setup();
}

// 在 setup 运行前删掉引擎自带的内建全局，模拟缺这个容器的旧引擎。
function runSetupWithout(globalNames) {
  const context = createContext({});
  const deletions = globalNames.map((name) => `delete globalThis.${name};`).join(" ");
  runInContext(`${deletions}\n${source}\nglobalThis.__setup = setup;`, context);
  return context.__setup();
}

const failures = [];
function check(label, actual, expected) {
  const pass = actual === expected;
  if (!pass) failures.push(`${label}: expected ${expected}, got ${actual}`);
  console.log(`${pass ? "ok  " : "FAIL"}  ${label} -> ${actual}`);
}

const absent = runSetup();
for (const [probe] of probes) check(`${probe} (容器不存在)`, absent[probe], false);

const withContainers = {};
for (const [, globalName, container] of probes) withContainers[globalName] = container;
const present = runSetup(withContainers);
for (const [probe] of probes) check(`${probe} (容器存在)`, present[probe], true);

const intlWithoutSupportedValuesOf = runSetup({ Intl: {} });
check(
  "intlSupportedValuesOf (Intl 存在、缺 supportedValuesOf)",
  intlWithoutSupportedValuesOf.intlSupportedValuesOf,
  false
);

const withoutStructuredClone = runSetup();
check("structuredClone (没有 structuredClone 全局)", withoutStructuredClone.structuredClone, false);

const withCapabilities = runSetup({
  Intl: { supportedValuesOf: function supportedValuesOf() { return []; } },
  structuredClone: function structuredClone() {}
});
check("intlSupportedValuesOf (Intl 与能力齐全)", withCapabilities.intlSupportedValuesOf, true);
check("structuredClone (能力齐全)", withCapabilities.structuredClone, true);

const withoutWeakRef = runSetupWithout(["WeakRef"]);
check("weakRef (WeakRef 不存在)", withoutWeakRef.weakRef, false);

const withoutBigInt = runSetupWithout(["BigInt"]);
check("bigintSqrt (BigInt 不存在)", withoutBigInt.bigintSqrt, false);

const withoutAtomics = runSetupWithout(["Atomics"]);
check("atomPause (Atomics 不存在)", withoutAtomics.atomPause, false);

const bigintWithoutSqrt = runSetup({ BigInt: {} });
check("bigintSqrt (BigInt 存在、缺 sqrt)", bigintWithoutSqrt.bigintSqrt, false);

const atomicsWithoutPause = runSetup({ Atomics: {} });
check("atomPause (Atomics 存在、缺 pause)", atomicsWithoutPause.atomPause, false);

const withProbeCapabilities = runSetup({
  WeakRef: function WeakRef() {},
  BigInt: { sqrt: function sqrt() {} },
  Atomics: { pause: function pause() {} }
});
check("weakRef (能力齐全)", withProbeCapabilities.weakRef, true);
check("bigintSqrt (能力齐全)", withProbeCapabilities.bigintSqrt, true);
check("atomPause (能力齐全)", withProbeCapabilities.atomPause, true);

check("setup() 自身的 key 数量", Object.keys(absent).length, 64);

// 这 19 项按 typeof 判能力，sentinel 也按 typeof 判容器；没有 globalThis 时仍要给出 false。
// 逐项移除被测能力，避免依赖 node 与目标引擎的版本差异。
const typeofProbes = [
  ["weakRef", "delete this.WeakRef"],
  ["findLast", "delete this.Array.prototype.findLast"],
  ["at", "delete this.Array.prototype.at"],
  ["objectHasOwn", "delete this.Object.hasOwn"],
  ["objectGroupBy", "delete this.Object.groupBy"],
  ["fromAsync", "delete this.Array.fromAsync"],
  ["toWellFormed", "delete this.String.prototype.toWellFormed"],
  ["setUnion", "delete this.Set.prototype.union"],
  ["arrayBufferTransfer", "delete this.ArrayBuffer.prototype.transfer; delete this.ArrayBuffer.prototype.transferToFixedLength"],
  ["withResolvers", "delete this.Promise.withResolvers"],
  ["promiseTry", "delete this.Promise.try"],
  ["regExpEscape", "delete this.RegExp.escape"],
  ["uint8arrayBase64", "delete this.Uint8Array.fromBase64"],
  ["atomPause", "delete this.Atomics.pause"],
  ["jsonRaw", "delete this.JSON.isRawJSON"],
  ["mapGetOrInsert", "delete this.Map.prototype.getOrInsert"],
  ["mathSumPrecise", "delete this.Math.sumPrecise"],
  ["bigintSqrt", "delete this.BigInt.sqrt"],
  // Symbol.dispose 是只读不可删的属性，整个 Symbol 换成一个没有 dispose 的对象。
  ["symbolDispose", "this.Symbol = { dispose: undefined }"]
];
const withoutGlobalThis = runSetup(
  {},
  `${typeofProbes.map(([, strip]) => `${strip};`).join("\n")}\ndelete this.globalThis;`
);
for (const [probe] of typeofProbes) check(`${probe} (没有 globalThis)`, withoutGlobalThis[probe], false);
check("setup() 自身的 key 数量（没有 globalThis）", Object.keys(withoutGlobalThis).length, 64);

// pages/catalog.json 的 probe.detector 必须是 detectors.js 实际注册的名字。
// 页面按 probe.id 取观测值，detector 只是说明字段，写错了页面也不会报错，
// 所以这里直接读两个真实文件对一遍，两个方向都查：detector 指向未注册的名字、
// 注册了名字却没有任何探针的 detector 指向它。失败时逐条打印 offending 的配对。
const registeredPattern = /^[ \t]*(?:ok|guarded|guardedFeature)\("([^"]+)"/gm;
const registered = new Set();
for (const match of source.matchAll(registeredPattern)) registered.add(match[1]);
const catalog = JSON.parse(readFileSync(join(here, "..", "pages", "catalog.json"), "utf8"));
const claimedDetectors = new Set(catalog.probes.map((probe) => probe.detector));

const catalogMismatches = [];
for (const probe of catalog.probes) {
  if (!registered.has(probe.id)) {
    catalogMismatches.push(`catalog.json 的 probe "${probe.id}" 在 detectors.js 里没有同名注册`);
  }
  if (!registered.has(probe.detector)) {
    catalogMismatches.push(`catalog.json 的 probe "${probe.id}" 的 detector 是 "${probe.detector}"，detectors.js 没有注册这个名字`);
  }
}
for (const name of registered) {
  if (!claimedDetectors.has(name)) {
    catalogMismatches.push(`detectors.js 注册了 "${name}"，catalog.json 里没有 probe 的 detector 指向它`);
  }
}

const catalogGate = catalogMismatches.length === 0;
console.log(
  `${catalogGate ? "ok  " : "FAIL"}  catalog.json 的 detector 与 detectors.js 的注册名一致` +
    `（${catalog.probes.length} 个 probe / ${registered.size} 个注册名）`
);
if (!catalogGate) {
  for (const mismatch of catalogMismatches) {
    console.log(`      ${mismatch}`);
    failures.push(mismatch);
  }
}

if (failures.length) {
  console.error(`\n${failures.length} 项失败：`);
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log("\n全部通过");
