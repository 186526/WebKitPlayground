/* 实测向量与 catalog.json 的对照算法。
   三态语义：null 表示「探针在这个环境里跑不起来，无法观测」，两侧任一为 null 就跳过该项，
   既不算支持也不算不支持。引擎里根本没有某个对象本身是实测结果，记 false。

   对外只暴露一个入口：
     WKMatch.match(observed, rows, probes, { groups, minCompared })
   observed 是 { probeId: true|false|null }，rows 是 catalog 的 safari 或 safariIos 数组。

   intervals 的含义：只放零差异的段，且每段参与比对的探针数不少于 minCompared。
   insufficient 在差异最少的那一段自身不足下限时返回，其中 intervals 只收那些自身达到下限的
   零差异段，所以它非空时列出的每一段都有足够的证据。页面把非空 intervals 当作精确命中显示
   （index.html 的 intervalsText 与 versionsLabel），不足下限的段因此不能进这个数组。
*/
(function (root) {
  "use strict";

  var MIN_COMPARED_DEFAULT = 8;

  function segments(rows, probes) {
    // 把相邻且特征向量完全相同的版本压成一段
    var out = [];
    var lastKey = null;
    for (var i = 0; i < rows.length; i++) {
      var key = probes.map(function (p) { return String(rows[i].features[p.id]); }).join("");
      if (key !== lastKey) {
        out.push({ from: rows[i].version, to: rows[i].version, versions: [rows[i].version], row: rows[i] });
        lastKey = key;
      } else {
        var tail = out[out.length - 1];
        tail.to = rows[i].version;
        tail.versions.push(rows[i].version);
      }
    }
    return out;
  }

  function effectiveGroups(groups, webObservable) {
    if (!groups) return null;
    if (webObservable === false) {
      return groups.filter(function (g) { return g !== "web"; });
    }
    return groups;
  }

  function compare(observed, row, probes, groups, webObservable) {
    var allowed = effectiveGroups(groups, webObservable);
    var compared = 0;
    var diffs = [];
    for (var i = 0; i < probes.length; i++) {
      var probe = probes[i];
      if (allowed && allowed.indexOf(probe.group) === -1) continue;
      var expected = row.features[probe.id];
      var actual = observed[probe.id];
      if (expected === null || expected === undefined) continue;
      if (actual === null || actual === undefined) continue;
      compared++;
      if (expected !== actual) {
        diffs.push({ id: probe.id, label: probe.label, group: probe.group, expected: expected, actual: actual });
      }
    }
    return { compared: compared, diffs: diffs };
  }

  function match(observed, rows, probes, options) {
    options = options || {};
    var groups = options.groups || null;
    var webObservable = options.webObservable !== false;
    var minCompared = options.minCompared || MIN_COMPARED_DEFAULT;
    var segs = segments(rows, probes);

    var best = null;
    var scored = segs.map(function (seg) {
      var result = compare(observed, seg.row, probes, groups, webObservable);
      var entry = { seg: seg, compared: result.compared, diffs: result.diffs };
      if (!best || entry.diffs.length < best.diffs.length) best = entry;
      return entry;
    });

    var exact = scored.filter(function (e) { return e.diffs.length === 0 && e.compared >= minCompared; });
    var exactIntervals = exact.map(function (e) {
      return { from: e.seg.from, to: e.seg.to, versions: e.seg.versions };
    });

    if (!best || best.compared === 0) {
      return { status: "insufficient", compared: 0, intervals: [], neighbors: [], note: "没有任何探针同时有实测值与参考值" };
    }

    if (best.compared < minCompared) {
      return {
        status: "insufficient",
        compared: best.compared,
        intervals: exactIntervals,
        neighbors: [],
        note: "参与比对的探针只有 " + best.compared + " 项，低于 " + minCompared + " 项下限，不给精确命中"
      };
    }

    if (exactIntervals.length > 0) {
      return { status: "exact", compared: best.compared, intervals: exactIntervals, neighbors: [] };
    }

    var ranked = scored.slice().sort(function (a, b) {
      if (a.diffs.length !== b.diffs.length) return a.diffs.length - b.diffs.length;
      return b.compared - a.compared;
    });
    var neighbors = ranked.slice(0, 2).map(function (e) {
      return {
        from: e.seg.from,
        to: e.seg.to,
        versions: e.seg.versions,
        compared: e.compared,
        diffs: e.diffs
      };
    });
    return { status: "none", compared: best.compared, intervals: [], neighbors: neighbors };
  }

  var api = { match: match, compare: compare, segments: segments };
  if (typeof module === "object" && module.exports) module.exports = api;
  root.WKMatch = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
