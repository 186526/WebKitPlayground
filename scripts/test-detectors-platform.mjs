/* 自检 pages/detectors.js 里八项「先判容器、再判能力」的宿主探针：
   scrollTimeline、trustedTypes、urlPattern、navigationApi、webTransport、
   weakRef、bigintSqrt、atomPause。
   按 index.html 的 Methodology 第 3 条，容器对象本身不存在是实测结果，记 false 而不是 null；
   前五项曾用 guarded 的 sentinel 分支记录 null，导致 matcher.js 跳过它们。
   同样的缺陷出现在 intlSupportedValuesOf、structuredClone、weakRef、bigintSqrt、atomPause 上：
   它们的 sentinel 直接判被测能力本身，能力缺失时记 null。这里一并覆盖这些项的三条路径。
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

function runSetup(globals) {
  const context = createContext(globals || {});
  runInContext(`${source}\nglobalThis.__setup = setup;`, context);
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

if (failures.length) {
  console.error(`\n${failures.length} 项失败：`);
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log("\n全部通过");
