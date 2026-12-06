/* 63 项运行时探针。每个函数只回答「这个能力现在能不能观测到」：
   true  = 存在且可用
   false = 对象存在但能力缺失，或语法能编译但语义不对
   null  = 探针在这个环境里跑不起来，无法判断（不参与版本比对）
   scrollTimeline、trustedTypes、urlPattern、navigationApi、webTransport 五项，
   容器对象本身不存在（例如 iOS 16.1 没有全局 ScrollTimeline）是实测结果，记 false，
   语义见 index.html 的 Methodology 第 3 条。

   仍会产生合法 null 的项里，cssPositionTry 需要 DOM 里的 CSS.supports 才能判定，
   wasm 系列要先用 WebAssembly 构造函数建出被测模块，没有 WebAssembly 就没有可观测对象。
   还有一批 guarded 探针的 sentinel 仍判容器存在性（weakRef、findLast、at、objectHasOwn 等），
   容器全局缺失时它们也记 null，按 Methodology 第 3 条应当记 false，不在本次范围内。

   在浏览器页面里 document 一定存在，web 组探针全部可观测。
   在无 DOM 的裸引擎（node、devicectl 里的 JavaScriptCore）里跑时，
   web 组的 false 只表示「没有 DOM」，不代表引擎缺这个能力，
   所以调用方要按 group 过滤，详见 index.html 的 runProbe()。

   float16Array、iteratorFrom、iterHelpers、iteratorConcat、disposableStack、temporal
   这六项都是纯 JavaScriptCore 能力，容器或被测对象不存在本身就是可观测的事实
   （这个引擎确实没有迭代器助手），记 false 才是正确语义。它们因此用常量 sentinel：
   null 只应留给「探针根本跑不起来」的情况（需要 DOM、需要构造函数才能建出被测对象）。
   注意 typeof Iterator.from 这类成员访问在 Iterator 未声明时会抛 ReferenceError，
   所以这几项的 fn 体必须先用 typeof Iterator === "function" 守卫容器再取成员。 */
function setup() {
  var out = {};
  function ok(name, fn) {
    try { out[name] = fn() === true; } catch (error) { out[name] = false; }
  }
  function guarded(name, sentinel, fn) {
    // sentinel 返回 false 表示「对象不存在」，这时记 null
    try {
      if (!sentinel()) { out[name] = null; return; }
      out[name] = fn() === true;
    } catch (error) {
      out[name] = null;
    }
  }
  function guardedFeature(name, sentinel, fn) {
    // 用于「能不能构造出这个模块」类探针（WASM）。
    // sentinel 为假（容器对象不存在）记 null；
    // sentinel 为真说明容器存在，构造失败等价于该能力不支持，记 false 而不是无法观测。
    try {
      if (!sentinel()) { out[name] = null; return; }
      out[name] = fn() === true;
    } catch (error) {
      out[name] = false;
    }
  }
  function hasGlobal(name) { return typeof globalThis !== "undefined" && typeof globalThis[name] !== "undefined"; }

  // ---- 早期阶梯 9 - 14 ----
  ok("shadowRoot", function () { return typeof ShadowRoot === "function"; });
  ok("asyncFunction", function () { return new Function("return (async function(){})()")() instanceof Promise; });
  ok("globalThis", function () { return typeof globalThis === "object"; });
  ok("objectFromEntries", function () { return typeof Object.fromEntries === "function"; });
  ok("promiseAllSettled", function () { return typeof Promise.allSettled === "function"; });
  ok("stringMatchAll", function () { return typeof String.prototype.matchAll === "function"; });
  ok("optionalChaining", function () { return new Function("var o = null; return o?.x === undefined;")(); });
  ok("resizeObserver", function () { return typeof ResizeObserver === "function"; });
  ok("bigintLiteral", function () { return new Function("return typeof 1n === 'bigint';")(); });
  guarded("weakRef", function () { return hasGlobal("WeakRef"); }, function () { return typeof WeakRef === "function"; });
  ok("intlSegmenter", function () { return typeof Intl === "object" && typeof Intl.Segmenter === "function"; });
  ok("promiseAny", function () { return typeof Promise.any === "function"; });
  ok("arrayFlat", function () { return typeof Array.prototype.flat === "function"; });
  ok("abortController", function () { return typeof AbortController === "function"; });
  ok("fetch", function () { return typeof fetch === "function"; });

  // ---- 15 - 16.3 ----
  ok("toSorted", function () { return typeof Array.prototype.toSorted === "function"; });
  ok("abortSignalTimeout", function () { return typeof AbortSignal === "function" && typeof AbortSignal.timeout === "function"; });
  ok("cssContainerRule", function () {
    return typeof CSSContainerRule === "function" || (typeof CSS !== "undefined" && CSS.supports && CSS.supports("container-type", "inline-size"));
  });
  ok("viewTransition", function () { return typeof Document !== "undefined" && typeof document.startViewTransition === "function"; });
  ok("errorCause", function () { return new Error("probe", { cause: 1 }).cause === 1; });
  guarded("findLast", function () { return hasGlobal("Array"); }, function () { return typeof Array.prototype.findLast === "function"; });
  guarded("at", function () { return hasGlobal("Array"); }, function () { return typeof Array.prototype.at === "function"; });
  guarded("objectHasOwn", function () { return hasGlobal("Object"); }, function () { return typeof Object.hasOwn === "function"; });
  guarded("intlSupportedValuesOf", function () { return typeof Intl === "object"; }, function () { return typeof Intl.supportedValuesOf === "function"; });
  ok("structuredClone", function () { return typeof structuredClone === "function"; });

  // ---- 16.4 - 17.6 ----
  ok("compressionStream", function () { return typeof CompressionStream === "function"; });
  guarded("durationFormat", function () { return typeof Intl === "object"; }, function () { return typeof Intl.DurationFormat === "function"; });
  guarded("fromAsync", function () { return hasGlobal("Array"); }, function () { return typeof Array.fromAsync === "function"; });
  guarded("toWellFormed", function () { return hasGlobal("String"); }, function () { return typeof String.prototype.toWellFormed === "function"; });
  guardedFeature("wasmSimd", function () { return typeof WebAssembly === "object"; }, function () {
    // v128 类型出现在模块字节里即说明引擎认得 SIMD 段
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,1,5,1,96,0,1,123,3,2,1,0,10,10,1,8,0,65,0,253,15,253,98,11]);
    new WebAssembly.Module(bytes);
    return true;
  });
  ok("regexpUnicodeSets", function () {
    if (typeof RegExp !== "function") return null;
    new RegExp("[\\p{Letter}]", "v");
    return true;
  });
  guarded("setUnion", function () { return hasGlobal("Set"); }, function () { return typeof Set.prototype.union === "function"; });
  guarded("arrayBufferTransfer", function () { return hasGlobal("ArrayBuffer"); }, function () {
    return typeof ArrayBuffer.prototype.transfer === "function" || typeof ArrayBuffer.prototype.transferToFixedLength === "function";
  });
  guarded("objectGroupBy", function () { return hasGlobal("Object"); }, function () { return typeof Object.groupBy === "function"; });
  guardedFeature("wasmExtConst", function () { return typeof WebAssembly === "object"; }, function () {
    // (global i32 (i32.add (i32.const 1) (i32.const 2)))
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,6,9,1,127,0,65,1,65,2,106,11]);
    new WebAssembly.Module(bytes);
    return true;
  });
  guarded("withResolvers", function () { return hasGlobal("Promise"); }, function () { return typeof Promise.withResolvers === "function"; });

  // ---- wasm 基线项（15.2 起） ----
  guardedFeature("wasmExceptions", function () { return typeof WebAssembly === "object"; }, function () {
    // tag 段（section id 13）：一条无参 tag
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,1,4,1,96,0,0,13,3,1,0,0]);
    new WebAssembly.Module(bytes);
    return true;
  });
  guardedFeature("wasmThreads", function () { return typeof WebAssembly === "object"; }, function () {
    // memory 段 flags = 0x03 表示 shared + 有上限
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,5,4,1,3,1,1]);
    new WebAssembly.Module(bytes);
    return true;
  });

  // ---- 18.0 - 18.6 ----
  guarded("float16Array", function () { return true; }, function () { return typeof Float16Array === "function"; });
  guarded("promiseTry", function () { return hasGlobal("Promise"); }, function () { return typeof Promise.try === "function"; });
  guarded("regExpEscape", function () { return hasGlobal("RegExp"); }, function () { return typeof RegExp.escape === "function"; });
  guarded("uint8arrayBase64", function () { return hasGlobal("Uint8Array"); }, function () { return typeof Uint8Array.fromBase64 === "function"; });
  guardedFeature("wasmGc", function () { return typeof WebAssembly === "object"; }, function () {
    // type 段（id 1）声明 3 字节：类型计数 1、0x5F 表示 struct、0 个字段。
    // 认不出 struct 的引擎在解析 type 段时报错，模块构造失败。
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,1,3,1,95,0]);
    new WebAssembly.Module(bytes);
    return true;
  });
  guardedFeature("wasmTailCalls", function () { return typeof WebAssembly === "object"; }, function () {
    // 一个 ()->i32 函数，函数体是 return_call 0x12 后跟目标函数索引 0（自身）。
    // 索引必须是合法的函数号；0x40 会被当成索引 64 而越界，所以不能写成 64。
    // 类型段声明 0 个参数，所以函数体不需要压栈；若改为声明参数，函数体必须先用 local.get 0
    // 把参数压栈，否则 return_call 报 not enough arguments on the stack。
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,1,5,1,96,0,1,127,3,2,1,0,10,6,1,4,0,18,0,11]);
    new WebAssembly.Module(bytes);
    return true;
  });
  guarded("atomPause", function () { return hasGlobal("Atomics"); }, function () { return typeof Atomics.pause === "function"; });
  guarded("iteratorFrom", function () { return true; }, function () { return typeof Iterator === "function" && typeof Iterator.from === "function"; });
  guarded("iterHelpers", function () { return true; }, function () {
    return typeof Iterator === "function" && typeof Iterator.prototype.map === "function";
  });
  guarded("jsonRaw", function () { return hasGlobal("JSON"); }, function () { return typeof JSON.isRawJSON === "function"; });

  // ---- 26 - 27.3 ----
  guarded("cssPositionTry", function () { return typeof CSS !== "undefined" && typeof CSS.supports === "function"; }, function () {
    return CSS.supports("position-try-fallbacks", "flip-block");
  });
  ok("scrollTimeline", function () { return typeof ScrollTimeline === "function"; });
  ok("trustedTypes", function () { return typeof trustedTypes === "object"; });
  ok("urlPattern", function () { return typeof URLPattern === "function"; });
  guarded("mapGetOrInsert", function () { return hasGlobal("Map"); }, function () { return typeof Map.prototype.getOrInsert === "function"; });
  guarded("mathSumPrecise", function () { return hasGlobal("Math"); }, function () { return typeof Math.sumPrecise === "function"; });
  ok("navigationApi", function () { return typeof Navigation === "function"; });
  guarded("iteratorConcat", function () { return true; }, function () { return typeof Iterator === "function" && typeof Iterator.concat === "function"; });
  ok("webTransport", function () { return typeof WebTransport === "function"; });
  guardedFeature("wasmJspi", function () { return typeof WebAssembly === "object"; }, function () {
    // JSPI 不靠模块字节判定：27.x 里这个能力表现为 API 表面，
    // WebAssembly.promising、WebAssembly.Suspending、WebAssembly.SuspendError 三者同时存在。
    if (typeof WebAssembly.promising !== "function") return false;
    if (typeof WebAssembly.Suspending !== "function") return false;
    return typeof WebAssembly.SuspendError === "function";
  });
  guarded("bigintSqrt", function () { return hasGlobal("BigInt"); }, function () { return typeof BigInt.sqrt === "function"; });
  guarded("disposableStack", function () { return true; }, function () { return typeof DisposableStack === "function"; });
  guarded("symbolDispose", function () { return hasGlobal("Symbol"); }, function () { return typeof Symbol.dispose === "symbol"; });
  guarded("temporal", function () { return true; }, function () { return typeof Temporal === "object"; });
  guardedFeature("wasmMemory64", function () { return typeof WebAssembly === "object"; }, function () {
    // memory 段（id 5）声明 3 字节：一条内存、limits flags 0x04 表示 64 位索引、初始页数 0。
    // 0x04 只在 memory64 提案里定义；不认这个 flag 的引擎按「非法 limits flags」拒绝解析。
    // 置信度低于上面三项：本环境没有能运行且不支持 memory64 的引擎做反证，
    // 这条「拒绝 0x04」的依据是 620.2.4 的 WasmSectionParser.cpp 只接受 0x00/0x01/0x03。
    var bytes = new Uint8Array([0,97,115,109,1,0,0,0,5,3,1,4,0]);
    new WebAssembly.Module(bytes);
    return true;
  });

  out.__engine = (typeof navigator === "object" && navigator.userAgent) || "JavaScriptCore";
  return out;
}
