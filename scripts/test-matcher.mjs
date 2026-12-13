/* 自检 pages/matcher.js：把实测向量对照到 Safari / iOS 版本区间。
   三态语义按 matcher.js 顶部约定：null 表示「探针在这个环境里跑不起来，无法观测」，
   两侧任一为 null 就跳过该项，既不算支持也不算不支持；参考值是 false 时是真实测量，照常参与比对。
   match() 的三种结果是 exact / none / insufficient，compare() 与 segments() 是它的两个内部步骤，
   也一起钉住，因为它们各自的边界决定了 match() 的答案。

   matcher.js 是给 <script src> 用的 UMD 脚本，末尾带 module.exports 分支，
   这里用 createRequire 按 CommonJS 读进来，不改被测文件。
   输入一律取真实的 pages/catalog.json：63 个 probe，safari 与 safariIos 各 51 行。
   需要特定特征组合的地方也从真实 probe 里取字段拼行，不另造 catalog，
   这样 probe 的 group 与页面调用时的分组过滤是同一份数据。
   只依赖 node 内置模块，运行方式：node scripts/test-matcher.mjs */

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const { match, compare, segments } = require(join(here, "..", "pages", "matcher.js"));
const catalog = JSON.parse(readFileSync(join(here, "..", "pages", "catalog.json"), "utf8"));

const TABLES = ["safari", "safariIos"];
const ALL_GROUPS = ["js", "wasm", "web"];
// 两张表的前两行版本号不同：Safari 是 9 与 9.1，iOS 是 9 与 9.3。
const FIRST_SEGMENT = { safari: "9,9.1", safariIos: "9,9.3" };

function probeById(id) {
  const probe = catalog.probes.find((candidate) => candidate.id === id);
  if (!probe) throw new Error(`pages/catalog.json 里没有 probe "${id}"`);
  return probe;
}

function pick(...ids) {
  return ids.map(probeById);
}

function rowOf(table, version) {
  const row = catalog[table].find((candidate) => candidate.version === version);
  if (!row) throw new Error(`pages/catalog.json 的 ${table} 没有 ${version} 这一行`);
  return row;
}

function observedFrom(row) {
  return Object.fromEntries(catalog.probes.map((probe) => [probe.id, row.features[probe.id]]));
}

const failures = [];
function record(label, ok, actual, expected) {
  console.log(`${ok ? "ok  " : "FAIL"}  ${label} -> ${actual}`);
  if (!ok) failures.push(`${label}: expected ${expected}, got ${actual}`);
}

function check(label, actual, expected) {
  record(label, actual === expected, actual, expected);
}

function checkJson(label, actual, expected) {
  const got = JSON.stringify(actual);
  record(label, got === JSON.stringify(expected), got, JSON.stringify(expected));
}

/* ---------------- 真实 catalog 的形状 ---------------- */
// 下面所有用例都读这一份 catalog，先确认它没有被换成别的东西：
// 探针数、分组计数、两张表的行数，以及每一行作为实测输入都精确命中自己所在的区间。
const groupCounts = {};
for (const probe of catalog.probes) groupCounts[probe.group] = (groupCounts[probe.group] || 0) + 1;
check("catalog.json 的 probe 数", catalog.probes.length, 63);
check("catalog.json 的 js 组", groupCounts.js, 40);
check("catalog.json 的 wasm 组", groupCounts.wasm, 8);
check("catalog.json 的 web 组", groupCounts.web, 15);

for (const table of TABLES) {
  const rows = catalog[table];
  const segs = segments(rows, catalog.probes);
  check(`${table} 的行数`, rows.length, 51);
  check(`${table} 的版本号无重复`, new Set(rows.map((row) => row.version)).size, rows.length);
  const incomplete = rows.filter((row) =>
    catalog.probes.some((probe) => !(probe.id in row.features))
  );
  check(`${table} 每行都写全 63 个 probe`, incomplete.length, 0);

  const missed = rows
    .filter((row) => {
      const result = match(observedFrom(row), rows, catalog.probes, {
        groups: ALL_GROUPS,
        minCompared: 8,
        webObservable: true
      });
      const own = segs.find((seg) => seg.versions.includes(row.version));
      return (
        result.status !== "exact" ||
        result.compared !== catalog.probes.length ||
        JSON.stringify(result.intervals) !== JSON.stringify([{ from: own.from, to: own.to, versions: own.versions }])
      );
    })
    .map((row) => row.version);
  check(`${table} 的 51 行各自精确命中自己所在的区间`, missed.join(","), "");
}

/* ---------------- 三态：null 跳过，false 照常比对 ---------------- */
// fetch 在 9 里是 false、在 17.5 里是 true，正好是「参考值 false 也是测量」的现成对照。
const row175 = rowOf("safari", "17.5");
const row9 = rowOf("safari", "9");
const fetchProbe = pick("fetch");

checkJson(
  "compare（参考值 null）跳过该项",
  compare({ fetch: true }, { ...row175, features: { ...row175.features, fetch: null } }, fetchProbe, null, true),
  { compared: 0, diffs: [] }
);
checkJson(
  "compare（实测 null）跳过该项",
  compare({ fetch: null }, row175, fetchProbe, null, true),
  { compared: 0, diffs: [] }
);
check(
  "compare（参考值 false、实测 false）计入 compared",
  compare({ fetch: false }, row9, fetchProbe, null, true).compared,
  1
);
checkJson(
  "compare（参考值 false 不当作缺失）",
  compare({ fetch: false }, row9, fetchProbe, null, true),
  { compared: 1, diffs: [] }
);
const falseAgainstTrue = compare({ fetch: false }, row175, fetchProbe, null, true);
check("compare（实测 false、参考 true）记一项差异", falseAgainstTrue.diffs.length, 1);
checkJson(
  "compare（实测 false、参考 true）写出两边的值",
  falseAgainstTrue.diffs.map((diff) => [diff.id, diff.expected, diff.actual]),
  [["fetch", true, false]]
);

const full175 = observedFrom(row175);
check(
  "compare（一项实测 null 时 compared 少 1）",
  compare({ ...full175, fetch: null }, row175, catalog.probes, null, true).compared,
  62
);
const falseFetch = compare({ ...full175, fetch: false }, row175, catalog.probes, null, true);
check("compare（一项实测 false 时 compared 不少）", falseFetch.compared, 63);
checkJson(
  "compare（一项实测 false 时只记该项差异）",
  falseFetch.diffs.map((diff) => [diff.id, diff.expected, diff.actual]),
  [["fetch", true, false]]
);

/* ---------------- 分组过滤 ---------------- */
check("compare（全组）", compare(full175, row175, catalog.probes, ALL_GROUPS, true).compared, 63);
check("compare（只 js）", compare(full175, row175, catalog.probes, ["js"], true).compared, 40);
check("compare（只 wasm）", compare(full175, row175, catalog.probes, ["wasm"], true).compared, 8);
check("compare（只 web）", compare(full175, row175, catalog.probes, ["web"], true).compared, 15);
check("compare（js+wasm）", compare(full175, row175, catalog.probes, ["js", "wasm"], true).compared, 48);
check(
  "compare（webObservable=false 的比对数等于 js+wasm）",
  compare(full175, row175, catalog.probes, ALL_GROUPS, false).compared,
  48
);

// 三个组各翻一项实测值：webObservable=true 时三组都该出现差异，
// webObservable=false 时只去掉 web 组那一项，js 与 wasm 的差异原样保留。
const flipped = {
  ...full175,
  asyncFunction: !full175.asyncFunction,
  wasmJspi: !full175.wasmJspi,
  viewTransition: !full175.viewTransition
};
const withWeb = compare(flipped, row175, catalog.probes, ALL_GROUPS, true);
const withoutWeb = compare(flipped, row175, catalog.probes, ALL_GROUPS, false);
check("compare（三组各翻一项记三项差异）", withWeb.diffs.length, 3);
checkJson(
  "compare（webObservable=false 只去掉 web 组）",
  withoutWeb.diffs.map((diff) => diff.id).sort(),
  ["asyncFunction", "wasmJspi"]
);
check("compare（webObservable=false 的 compared 少 15）", withoutWeb.compared, 48);
checkJson(
  "compare（webObservable=false 后 web 组一项不剩）",
  withoutWeb.diffs.filter((diff) => diff.group === "web"),
  []
);
check(
  "compare（groups 为 null 时不过滤）",
  compare(full175, row175, catalog.probes, null, false).compared,
  63
);

/* ---------------- match：没有任何一项同时有实测值与参考值 ---------------- */
function summary(result) {
  return {
    status: result.status,
    compared: result.compared,
    intervals: result.intervals,
    neighbors: result.neighbors
  };
}

const allNull = Object.fromEntries(catalog.probes.map((probe) => [probe.id, null]));
for (const table of TABLES) {
  checkJson(
    `${table} 没有实测值时返回 insufficient 且 compared 为 0`,
    summary(match({}, catalog[table], catalog.probes, { groups: ALL_GROUPS, minCompared: 8 })),
    { status: "insufficient", compared: 0, intervals: [], neighbors: [] }
  );
  checkJson(
    `${table} 实测值全为 null 时同样 compared 为 0`,
    summary(match(allNull, catalog[table], catalog.probes, { groups: ALL_GROUPS, minCompared: 8 })),
    { status: "insufficient", compared: 0, intervals: [], neighbors: [] }
  );
}

/* ---------------- match：minCompared 下限两侧 ---------------- */
// 下面 8 项探针在两张表里一起唯一确定 17.4–17.6 这一段（由 catalog 实测选出），
// 少一项就只够把范围缩到九个候选段，正好落在下限的两侧。
const COVER = [
  "shadowRoot",
  "asyncFunction",
  "arrayFlat",
  "abortController",
  "promiseAllSettled",
  "optionalChaining",
  "arrayBufferTransfer",
  "viewTransition"
];

for (const table of TABLES) {
  const row = rowOf(table, "17.5");
  const observed = (ids) => Object.fromEntries(ids.map((id) => [id, row.features[id]]));
  const options = { groups: ALL_GROUPS, minCompared: 8, webObservable: true };

  const exact = match(observed(COVER), catalog[table], catalog.probes, options);
  check(`${table} 8 项探针达到下限时状态为 exact`, exact.status, "exact");
  check(`${table} 8 项探针的 compared`, exact.compared, 8);
  checkJson(
    `${table} 8 项探针只给出 17.4–17.6`,
    exact.intervals,
    [{ from: "17.4", to: "17.6", versions: ["17.4", "17.5", "17.6"] }]
  );
  checkJson(`${table} exact 不返回最近邻`, exact.neighbors, []);

  const thin = match(observed(COVER.slice(0, 7)), catalog[table], catalog.probes, options);
  check(`${table} 7 项探针低于下限时状态为 insufficient`, thin.status, "insufficient");
  check(`${table} 7 项探针的 compared`, thin.compared, 7);
  checkJson(`${table} insufficient 不返回最近邻`, thin.neighbors, []);

  const defaulted = match(observed(COVER), catalog[table], catalog.probes, {
    groups: ALL_GROUPS,
    webObservable: true
  });
  check(
    `${table} 省略 minCompared 时取下限 8`,
    `${defaulted.status}/${defaulted.compared}`,
    "exact/8"
  );

  // 上面那条区分不开默认值：8 项零差异在 1 到 8 的任何下限下都答 exact，把默认值改成 1 也照样通过。
  // 能测出默认值的是 7 项：默认 8 时低于下限答 insufficient，默认被改小到 7 或更低就变成 exact。
  const thinDefaulted = match(observed(COVER.slice(0, 7)), catalog[table], catalog.probes, {
    groups: ALL_GROUPS,
    webObservable: true
  });
  check(
    `${table} 省略 minCompared 时 7 项探针低于默认下限`,
    `${thinDefaulted.status}/${thinDefaulted.compared}`,
    "insufficient/7"
  );
}

/* ---------------- segments：只合并相邻且整行特征相同的版本 ---------------- */
for (const table of TABLES) {
  const rows = catalog[table];
  const segs = segments(rows, catalog.probes);
  const keyOf = (row) => catalog.probes.map((probe) => String(row.features[probe.id])).join(",");

  check(`${table} 的区间数`, segs.length, 24);
  check(
    `${table} 各段版本按原顺序拼回整张表`,
    segs.flatMap((seg) => seg.versions).join(","),
    rows.map((row) => row.version).join(",")
  );
  checkJson(
    `${table} 每段内部整行特征相同`,
    segs.filter((seg) => new Set(seg.versions.map((version) => keyOf(rowOf(table, version)))).size !== 1).map((seg) => seg.from),
    []
  );
  checkJson(
    `${table} 相邻两段的整行特征不同`,
    segs.slice(1).filter((seg, index) => keyOf(seg.row) === keyOf(segs[index].row)).map((seg) => seg.from),
    []
  );
  checkJson(
    `${table} 每段的 from/to 取段首与段尾版本`,
    segs.filter((seg) => seg.from !== seg.versions[0] || seg.to !== seg.versions[seg.versions.length - 1]).map((seg) => seg.from),
    []
  );
  check(
    `${table} 确实压出了多行段`,
    segs.filter((seg) => seg.versions.length > 1).length > 0,
    true
  );
  check(`${table} 首段从 9 开始`, segs[0].versions.join(","), FIRST_SEGMENT[table]);
  check(`${table} 末段是 27.3`, segs[segs.length - 1].versions.join(","), "27.3");

  // 真实 catalog 里没有「首尾向量相同、中间不同」的相邻排列，只靠上面的 24 段测不出「只合并相邻」
  // 与「按 key 全局合并」的区别：两种实现在真实表上答案相同。这里把 9、17.5、9 三行依次喂进去，
  // 全局合并的实现在首尾两行上会并成一段，正确答案是三段且顺序不变。
  checkJson(
    `${table} 首尾同行中间不同时不跨过中间行合并`,
    segments([rowOf(table, "9"), rowOf(table, "17.5"), rowOf(table, "9")], catalog.probes).map(
      (seg) => seg.versions.join(",")
    ),
    ["9", "17.5", "9"]
  );
}

/* ---------------- match：none 的最近邻排序 ---------------- */
// 三段各有差异：1 号差两项，2 号差一项且 only 3 项可比，3 号差一项且 4 项可比。
// 期望先按差异数升序，同差异数时按 compared 降序，只返回两段。
const rankProbes = pick("shadowRoot", "asyncFunction", "viewTransition", "wasmTailCalls");
const rankObserved = { shadowRoot: true, asyncFunction: true, viewTransition: true, wasmTailCalls: true };
const rankRows = [
  { version: "1", features: { shadowRoot: true, asyncFunction: false, viewTransition: false, wasmTailCalls: true } },
  { version: "2", features: { shadowRoot: true, asyncFunction: true, viewTransition: false, wasmTailCalls: null } },
  { version: "3", features: { shadowRoot: true, asyncFunction: true, viewTransition: false, wasmTailCalls: true } }
];
const ranked = match(rankObserved, rankRows, rankProbes, { groups: ALL_GROUPS, minCompared: 3 });
check("三段都不等且达到下限时状态为 none", ranked.status, "none");
check("none 的 compared 取差异最少的一段", ranked.compared, 3);
checkJson(
  "none 的最近邻先按差异数升序、再按 compared 降序，且最多两段",
  ranked.neighbors.map((neighbor) => `${neighbor.from}:${neighbor.diffs.length}/${neighbor.compared}`),
  ["3:1/4", "2:1/3"]
);
checkJson("none 不返回精确区间", ranked.intervals, []);

// 真实 catalog 上的全反实测值：没有任何精确命中，两个最近邻都差 26/27 项。
const inverted = Object.fromEntries(catalog.probes.map((probe) => [probe.id, !row175.features[probe.id]]));
const far = match(inverted, catalog.safari, catalog.probes, { groups: ALL_GROUPS, minCompared: 8, webObservable: true });
check("真实 catalog 上全反的实测值状态为 none", far.status, "none");
check("真实最近邻最多两段", far.neighbors.length, 2);
check(
  "真实最近邻的差异数按升序排列",
  far.neighbors.map((neighbor) => neighbor.diffs.length).join(","),
  far.neighbors.map((neighbor) => neighbor.diffs.length).slice().sort((left, right) => left - right).join(",")
);

/* ---------------- insufficient 结果里的 intervals 只收达到下限的零差异段 ---------------- */
// 1 号只有 1 项可比、零差异；2 号 4 项可比、差一项；3 号 4 项可比、零差异（后加）。
// 下限 4 时 1 号不配当精确区间，3 号配。证据不足的状态由 1 号决定，区间由各自的 compared 决定。
const gateProbes = pick("shadowRoot", "asyncFunction", "viewTransition", "wasmTailCalls");
const gateObserved = { shadowRoot: true, asyncFunction: true, viewTransition: true, wasmTailCalls: true };
const thinZeroDiff = {
  version: "1",
  features: { shadowRoot: true, asyncFunction: null, viewTransition: null, wasmTailCalls: null }
};
const thickWithDiff = {
  version: "2",
  features: { shadowRoot: true, asyncFunction: true, viewTransition: true, wasmTailCalls: false }
};
const thickZeroDiff = {
  version: "3",
  features: { shadowRoot: true, asyncFunction: true, viewTransition: true, wasmTailCalls: true }
};

const thinOnly = match(gateObserved, [thinZeroDiff, thickWithDiff], gateProbes, {
  groups: ALL_GROUPS,
  minCompared: 4
});
check("证据不足时状态为 insufficient", thinOnly.status, "insufficient");
check("证据不足的 compared 取差异最少的一段", thinOnly.compared, 1);
checkJson("少于下限的零差异段不返回为精确区间", thinOnly.intervals, []);

const mixed = match(gateObserved, [thinZeroDiff, thickWithDiff, thickZeroDiff], gateProbes, {
  groups: ALL_GROUPS,
  minCompared: 4
});
check("混有厚段时状态仍是 insufficient", mixed.status, "insufficient");
check("混有厚段时的 compared 仍取差异最少的一段", mixed.compared, 1);
checkJson(
  "达到下限的零差异段仍然返回",
  mixed.intervals,
  [{ from: "3", to: "3", versions: ["3"] }]
);

if (failures.length) {
  console.error(`\n${failures.length} 项失败：`);
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log("\n全部通过");
