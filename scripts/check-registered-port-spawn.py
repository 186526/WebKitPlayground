#!/usr/bin/env python3
# 黄金文本检查比较补丁原文，不能证明运行时控制流。
# 补丁文件另以 SHA-256 整体校验。区间检查负责定位差异，哈希负责证明没有
# 未被区间覆盖的改动。改补丁必须同时更新本脚本里的哈希与对应区间常量，
# 否则哈希先失败，失败信息会点明要改哪个常量。
"""Check the registered-port spawn contract and XPC cleanup in three patches.

Each patch is pinned twice: one SHA-256 over the whole file, and the golden text of the regions
that carry the contract. The digest is the outer gate, so an edit anywhere in a pinned patch fails
here, and the message names the constant to update in this script. The region checks then say
where the text moved.

  ios18-xpc-registered-port-ui.patch
    `launchWithRegisteredPort` spawns the helper through a registered Mach port and returns false,
    so the caller falls through to named XPC, when the port or the spawn is unavailable;
    `markHelperDebuggable` runs before the child can reach its first JIT page; every temporary
    listener is cancelled before it is released.
  ios18-xpc-registered-port-helper.patch
    The helper adopts the connection from the designated registered slot, releases every right
    `mach_ports_lookup` returned, and runs the main run loop instead of `dispatch_main`.
  ios18-public-sdk-xpc-main.patch
    The named-listener arm stops calling `xpc_main` and drives that same run loop.

Open boundary in the UI patch: the registered-port block is compared as the hunk it is written in,
which begins at its own `#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)`. The `#else` of
`#if USE(EXTENSIONKIT)` that encloses the block is context this patch no longer carries, because
commit f21c874 re-anchored the hunk for the 626 tree. The check therefore proves the guard as
written, the order of the statements under it, and that named XPC follows it; it does not prove
which arm of `USE(EXTENSIONKIT)` the hunk lands in. The device evidence for that enclosure is in
docs/ios16-registered-port-spawn-gate.md.
"""

import argparse
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
import re
import sys


PATCHES = Path(__file__).resolve().parents[1] / "patches"
UI_PATCH = PATCHES / "ios18-xpc-registered-port-ui.patch"
HELPER_PATCH = PATCHES / "ios18-xpc-registered-port-helper.patch"
XPC_MAIN_PATCH = PATCHES / "ios18-public-sdk-xpc-main.patch"
UI_PATCH_SHA256 = "8f91eb3992612a62b620eaf91d86f214cb88c4809cb63242b0c4dd2f1f4e4b5e"
HELPER_PATCH_SHA256 = "32dcc933f4c0b84b54429f0092474072266c90599a07b11ebea44f249685d5c3"
XPC_MAIN_PATCH_SHA256 = "d1775e843819b492a8a2f6cde9cb84dd73e3e84db92e6513a8e0a04bbb79d103"
# The hunk that makes registered-port spawn the default in launchProcess. It is compared whole, so
# the guard, the opt-out test, the spawn attempt, the fallback log and the named-XPC lines after it
# are one unit. The guard reads `#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)` and not
# `&& !USE(EXTENSIONKIT)` because f21c874 re-anchored this hunk on text both the 18.3 and 626 trees
# carry. The enclosing `#else` of `#if USE(EXTENSIONKIT)` is therefore context this patch no longer
# has, and this region cannot prove which arm the block lands in; see the module docstring.
LAUNCH_BLOCK = '''+#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)
+    // Registered-port spawn is the default; set WK_HELPER_SPAWN=launchd to use named XPC.
+    if (auto mode = getenv("WK_HELPER_SPAWN"); !mode || strcmp(mode, "launchd")) {
+        if (registeredPortsFunction() && launchWithRegisteredPort(name))
+            return;
+        RELEASE_LOG_ERROR(IPC, "Registered-port spawn unavailable or failed; falling back to named XPC launch for %s", name.characters());
+    }
+#endif
     m_xpcConnection = adoptOSObject(xpc_connection_create(name, nullptr));
     finishLaunchingProcess(name);
 #endif
 }'''
LAUNCH_FUNCTION = '''bool ProcessLauncher::launchWithRegisteredPort(ASCIILiteral name)
{
    ASSERT(RunLoop::isMain());
    auto weakLauncher = ThreadSafeWeakPtr { *this };
    auto failBeforeConnection = [weakLauncher] {
        if (auto launcher = weakLauncher.get(); launcher && launcher->isLaunching() && launcher->m_client)
            launcher->didFinishLaunchingProcess(0, { });
    };

    // No DYLD_* precondition. This spawns the stub at
    // /var/jb/Library/Frameworks/WebKit.framework/XPCServices/<name>.xpc/<name>, an arm64e
    // executable with two LC_RPATH entries (/var/jb/Library/Frameworks, /var/jb/usr/lib)
    // and four LC_DYLD_ENVIRONMENT entries, depending on @rpath/WebKit.framework/WebKit;
    // dyld resolves the same 18.3 image through those embedded paths whether or not the
    // UI process exports DYLD_FRAMEWORK_PATH, __XPC_DYLD_FRAMEWORK_PATH or
    // DYLD_LIBRARY_PATH. patches/ios18-public-sdk-xpc-main.patch adds the same two
    // directories to the stub's link-time load commands as a second source. An earlier
    // version refused to spawn unless all three variables were non-empty, returned true
    // without spawning, so the launch failed with pid 0 and named XPC was unreachable.

    m_registeredPortListener = adoptOSObject(xpc_connection_create(nullptr, dispatch_get_main_queue()));
    if (!m_registeredPortListener)
        return false;

    xpc_connection_set_event_handler(m_registeredPortListener.get(), ^(xpc_object_t event) {
        auto launcher = weakLauncher.get();
        if (!launcher || !launcher->m_registeredPortListener)
            return;
        launcher->cancelRegisteredPortListener();
        if (xpc_get_type(event) != XPC_TYPE_CONNECTION) {
            launcher->terminateXPCConnection();
            failBeforeConnection();
            return;
        }
        launcher->m_xpcConnection = static_cast<xpc_connection_t>(event);
        xpc_connection_set_target_queue(launcher->m_xpcConnection.get(), dispatch_get_main_queue());
        launcher->finishLaunchingProcess(name);
    });
    xpc_connection_resume(m_registeredPortListener.get());

    auto endpoint = adoptOSObject(xpc_endpoint_create(m_registeredPortListener.get()));
    mach_port_t listenerPort = MACH_PORT_NULL;
    if (endpoint) {
        // iPadOS 16.1 libxpc stores the endpoint's borrowed send right at this offset.
        constexpr size_t endpointPortOffset = 0x18;
        auto bytes = static_cast<const uint8_t*>((__bridge const void*)endpoint.get());
        memcpy(&listenerPort, bytes + endpointPortOffset, sizeof(listenerPort));
    }

    mach_port_type_t portType;
    auto result = mach_port_type(mach_task_self(), listenerPort, &portType);
    if (result != KERN_SUCCESS || !(portType & MACH_PORT_TYPE_SEND)) {
        RELEASE_LOG_ERROR(IPC, "WK_HELPER_SPAWN_FALLBACK: no registered send right for %s; using named XPC", name.characters());
        cancelRegisteredPortListener();
        return false;
    }

    pid_t helperPID = 0;
    if (auto error = spawnHelperWithRegisteredPort(helperPID, name, listenerPort)) {
        RELEASE_LOG_ERROR(IPC, "Could not spawn %s with a registered port: %s", name.characters(), strerror(error));
        cancelRegisteredPortListener();
        return false;
    }

    // The helper blocks in CFRunLoopRun until this process sends it the bootstrap message on
    // the main queue, and JSC::initialize() runs only after that message arrives. Marking the
    // helper here, while the main thread is still inside this function, therefore always
    // completes before the helper can reach its first JIT code page.
    markHelperDebuggable(helperPID);

    auto childExitSource = adoptOSObject(dispatch_source_create(DISPATCH_SOURCE_TYPE_PROC, helperPID, DISPATCH_PROC_EXIT, dispatch_get_main_queue()));
    if (!childExitSource) {
        kill(helperPID, SIGKILL);
        dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{ reapSpawnedHelper(helperPID); });
        cancelRegisteredPortListener();
        return false;
    }

    m_spawnedHelperPID = helperPID;
    dispatch_source_set_event_handler(childExitSource.get(), ^{
        reapSpawnedHelper(helperPID);
        dispatch_source_cancel(childExitSource.get());
        auto launcher = weakLauncher.get();
        if (!launcher)
            return;
        launcher->m_spawnedHelperPID = 0;
        if (launcher->m_registeredPortListener) {
            launcher->cancelRegisteredPortListener();
            failBeforeConnection();
        }
    });
    dispatch_resume(childExitSource.get());

    RunLoop::main().dispatchAfter(registeredPortLaunchTimeout, [weakLauncher, failBeforeConnection] {
        auto launcher = weakLauncher.get();
        if (!launcher || !launcher->m_registeredPortListener)
            return;
        launcher->terminateXPCConnection();
        failBeforeConnection();
    });
    return true;
}'''
MARK_HELPER_DEBUGGABLE = '''static void markHelperDebuggable(pid_t helperPID)
{
    // jbctl marks a process debugged for as long as the process lives. Without the marking
    // the kernel ends the helper with PAC_EXCEPTION inside
    // JSC::LinkBuffer::copyCompactAndLinkCode, reached from JSC::LLInt::initialize, when JSC
    // first writes a JIT code page. uid 501 may mark its own children, so no root is needed,
    // nothing is written to disk, and the marking stops existing when the helper exits. The
    // device has no shell, so jbctl is started with posix_spawn rather than system().
    auto pidText = String::number(helperPID).utf8();
    char* arguments[] = { const_cast<char*>(jbctlExecutable), const_cast<char*>(jbctlMarkCommand), const_cast<char*>(pidText.data()), nullptr };
    char* environment[] = { nullptr };

    // The objects are initialised rather than passed as null, the shape the device measurement
    // in tools/idevice-webkit/src/claim_images.c used.
    posix_spawn_file_actions_t fileActions;
    if (auto error = posix_spawn_file_actions_init(&fileActions)) {
        RELEASE_LOG_ERROR(IPC, "Could not mark helper %d debugged: posix_spawn_file_actions_init returned %s", helperPID, strerror(error));
        return;
    }
    auto destroyFileActions = makeScopeExit([&] { posix_spawn_file_actions_destroy(&fileActions); });
    posix_spawnattr_t attributes;
    if (auto error = posix_spawnattr_init(&attributes)) {
        RELEASE_LOG_ERROR(IPC, "Could not mark helper %d debugged: posix_spawnattr_init returned %s", helperPID, strerror(error));
        return;
    }
    auto destroyAttributes = makeScopeExit([&] { posix_spawnattr_destroy(&attributes); });

    pid_t jbctlPID = 0;
    if (auto error = posix_spawn(&jbctlPID, jbctlExecutable, &fileActions, &attributes, arguments, environment)) {
        RELEASE_LOG_ERROR(IPC, "Could not mark helper %d debugged: posix_spawn returned %s", helperPID, strerror(error));
        return;
    }

    // jbctl exits as soon as it has marked the process, and the helper is already spawned, so
    // the wait is polled: a jbctl that never exits must not hold the launch, and a marking
    // that fails only means the helper may crash.
    int status = 0;
    for (int step = 0; step < jbctlWaitSteps; ++step) {
        auto waited = waitpid(jbctlPID, &status, WNOHANG);
        if (waited == jbctlPID) {
            if (status != 0)
                RELEASE_LOG_ERROR(IPC, "Could not mark helper %d debugged: jbctl exited with status %d", helperPID, status);
            return;
        }
        if (waited == -1 && errno != EINTR) {
            RELEASE_LOG_ERROR(IPC, "Could not mark helper %d debugged: waitpid returned -1 with errno %d", helperPID, errno);
            return;
        }
        usleep(jbctlWaitStepMilliseconds * 1000);
    }
    // A jbctl that never exits is killed and reaped so it does not outlive the launch as a
    // child of the UI process; SIGKILL makes the blocking wait return without delay.
    kill(jbctlPID, SIGKILL);
    while (waitpid(jbctlPID, &status, 0) == -1 && errno == EINTR) { }
    RELEASE_LOG_ERROR(IPC, "Could not mark helper %d debugged: jbctl still running after %d ms", helperPID, jbctlWaitSteps * jbctlWaitStepMilliseconds);
}'''
CANCEL_FUNCTION = '''void ProcessLauncher::cancelRegisteredPortListener()
{
    if (auto listener = std::exchange(m_registeredPortListener, nullptr))
        xpc_connection_cancel(listener.get());
}'''
HELPER_FUNCTION = '''static OSObjectPtr<xpc_connection_t> createRegisteredPortConnection()
{
    const char* slotValue = getenv("WK_HELPER_REGISTERED_SLOT");
    if (!slotValue || !*slotValue || strspn(slotValue, "0123456789") != strlen(slotValue)) {
        RELEASE_LOG_FAULT(IPC, "Exiting: WK_HELPER_REGISTERED_SLOT must be a decimal index");
        return { };
    }
    errno = 0;
    auto slot = strtoul(slotValue, nullptr, 10);
    if (errno == ERANGE) {
        RELEASE_LOG_FAULT(IPC, "Exiting: WK_HELPER_REGISTERED_SLOT is out of range");
        return { };
    }

    mach_port_array_t registeredPorts = nullptr;
    mach_msg_type_number_t registeredPortCount = 0;
    auto task = mach_task_self();
    auto lookupResult = mach_ports_lookup(task, &registeredPorts, &registeredPortCount);
    if (lookupResult != KERN_SUCCESS) {
        RELEASE_LOG_FAULT(IPC, "Exiting: mach_ports_lookup failed (%d)", lookupResult);
        return { };
    }

    OSObjectPtr<xpc_connection_t> connection;
    auto port = slot < registeredPortCount ? registeredPorts[slot] : MACH_PORT_NULL;
    mach_port_type_t portType = 0;
    if (slot >= registeredPortCount)
        RELEASE_LOG_FAULT(IPC, "Exiting: registered slot %lu is beyond the port array", slot);
    else if (!MACH_PORT_VALID(port) || mach_port_type(task, port, &portType) != KERN_SUCCESS || !(portType & MACH_PORT_TYPE_SEND))
        RELEASE_LOG_FAULT(IPC, "Exiting: registered slot %lu does not contain a send right", slot);
    else {
        auto placeholder = adoptOSObject(xpc_connection_create(nullptr, nullptr));
        auto endpoint = adoptOSObject(xpc_endpoint_create(placeholder.get()));
        // The device's iOS 16.1 libxpc stores the endpoint's send right at this offset.
        constexpr size_t endpointPortOffset = 0x18;
        auto* endpointPort = reinterpret_cast<mach_port_t*>(static_cast<char*>((__bridge void*)endpoint.get()) + endpointPortOffset);
        auto placeholderPort = *endpointPort;
        *endpointPort = port;
        connection = adoptOSObject(xpc_connection_create_from_endpoint(endpoint.get()));
        // Restore the owned right so endpoint destruction releases it; the lookup owns port.
        *endpointPort = placeholderPort;
        endpoint = nullptr;
        // The placeholder is never activated. Cancel it before releasing its last reference.
        xpc_connection_cancel(placeholder.get());
    }

    // Release every right returned by lookup; only the designated slot is used to connect.
    for (mach_msg_type_number_t index = 0; index < registeredPortCount; ++index) {
        if (MACH_PORT_VALID(registeredPorts[index]))
            mach_port_deallocate(task, registeredPorts[index]);
    }
    if (registeredPortCount)
        vm_deallocate(task, reinterpret_cast<vm_address_t>(registeredPorts), registeredPortCount * sizeof(mach_port_t));
    return connection;
}'''
DESTROY_BLOCK = ''' void ProcessLauncher::platformDestroy()
 {
+#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR) && !USE(EXTENSIONKIT)
+    if (m_spawnedHelperPID)
+        terminateXPCConnection();
+#endif
 #if USE(EXTENSIONKIT)'''
TERMINATE_BLOCK = ''' void ProcessLauncher::terminateXPCConnection()
 {
+#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR) && !USE(EXTENSIONKIT)
+    cancelRegisteredPortListener();
+    if (m_spawnedHelperPID)
+        kill(m_spawnedHelperPID, SIGKILL);
+#endif
+
     if (!m_xpcConnection)'''
HELPER_LISTENER_BLOCK = '''+            if (!registeredPortBootstrapState.compare_exchange_strong(bootstrapState, RegisteredPortBootstrapState::TimedOut))
+                return;
+            RELEASE_LOG_FAULT(IPC, "Exiting: registered-port client timed out waiting for bootstrap");
+            exitProcess(EXIT_FAILURE);
+        });
+        XPCServiceEventHandler(connection.get());
+        // Keep main-queue work on the main thread; dispatch_main unbinds it (probe19).
+        runXPCServiceMainRunLoop();
+    }
+
+    RELEASE_LOG(IPC, "XPCServiceMain: launchd listener (WK_HELPER_LAUNCH_MODE did not select registered-port)");
     // xpc_main is marked API_UNAVAILABLE(ios), so reproduce what it does.
     // What it does is listen, not dial: on this device it reads XPC_SERVICE_NAME and calls
     // xpc_connection_create_listener, and the handler it wraps receives each connection launchd'''
NAMED_LISTENER_RUN_LOOP = '''+    xpc_connection_resume(listener);
+    runXPCServiceMainRunLoop();
+#endif'''
XPC_MAIN_RUN_LOOP = '''[[noreturn]] static void runXPCServiceMainRunLoop()
{
    // On iPadOS 16.1, dispatch_main calls pthread_exit and libdispatch unbinds
    // the main queue from the main thread (probe19: main_np=0). CFRunLoopRun
    // keeps WorkQueue::main().dispatchSync on the main thread (probe20: main_np=1).
    // This satisfies InitializeWebKit2's main-thread assertion when the
    // InitializeWebKit2MainThreadAssertion SDK-aligned behavior is disabled.
    CFRunLoopRun();
    RELEASE_LOG_FAULT(IPC, "Exiting: XPC service main run loop returned");
    exitProcess(EXIT_FAILURE);
}'''
CANCEL_REFERENCES_OUTSIDE_LAUNCH = 3  # Declaration, definition, and terminateXPCConnection call.
CPP_TOKENS = re.compile(r'''//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{}]''', re.DOTALL)


def patched_hunks(patch):
    return ["\n".join(line[1:] for line in hunk.split("\n") if line.startswith(("+", " "))
                      and not line.startswith("+++"))
            for hunk in re.split(r"^@@ .*\n", patch, flags=re.MULTILINE)[1:]]


def compare_text(expected, actual):
    if expected == actual:
        return
    for number, (expected_line, actual_line) in enumerate(
            zip_longest(expected.split("\n"), actual.split("\n")), start=1):
        if expected_line != actual_line:
            raise ValueError(f"{expected.splitlines()[0]}, line {number}: expected {expected_line!r}, got {actual_line!r}")


def find_unique(texts, signature):
    pattern = re.compile(r"^" + re.escape(signature) + r"[ \t]*$", re.MULTILINE)
    matches = [(text, match.start()) for text in texts for match in pattern.finditer(text)]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {signature}, got {len(matches)}")
    return matches[0]


def check_function(hunks, expected):
    signature = expected.split("\n", 1)[0]
    hunk, start = find_unique(hunks, signature)
    opening = start + len(signature) + 1
    if hunk[start:opening + 1] != signature + "\n{":
        compare_text(expected, hunk[start:])
    depth = 0
    for token in CPP_TOKENS.finditer(hunk, opening):
        if token[0] == "{":
            depth += 1
        if token[0] == "}":
            depth -= 1
            if depth == 0:
                end = hunk.find("\n", token.end())
                compare_text(expected, hunk[start:end] if end != -1 else hunk[start:])
                return
    raise ValueError(f"unbalanced braces in {signature}")


def check_anchored_block(patch, expected, *, whole_hunk=False):
    signature = expected.split("\n", 1)[0]
    if whole_hunk:
        hunks = re.split(r"^@@ .*\n", patch, flags=re.MULTILINE)[1:]
        hunk, _ = find_unique(hunks, signature)
        actual = hunk.removesuffix("\n")
    else:
        raw_patch, start = find_unique([patch], signature)
        actual = "\n".join(raw_patch[start:].split("\n")[:len(expected.splitlines())])
    compare_text(expected, actual)


def check_launch_block(patch, source):
    find_unique([patch], LAUNCH_BLOCK.split("\n", 1)[0])
    check_anchored_block(patch, LAUNCH_BLOCK, whole_hunk=True)
    if source.count('getenv("WK_HELPER_SPAWN")') != 1:
        raise ValueError("expected one registered-port launch mode selector")


def check_ui(patch):
    hunks = patched_hunks(patch)
    source = "\n".join(hunks)
    check_launch_block(patch, source)
    if patch.splitlines().count("+    bool launchWithRegisteredPort(ASCIILiteral);") != 1:
        raise ValueError("expected exactly one added boolean launchWithRegisteredPort declaration")
    check_function(hunks, LAUNCH_FUNCTION)
    check_function(hunks, MARK_HELPER_DEBUGGABLE)
    check_function(hunks, CANCEL_FUNCTION)
    check_anchored_block(patch, DESTROY_BLOCK)
    check_anchored_block(patch, TERMINATE_BLOCK)
    # JavaScriptCoreUseJIT is not a JSC switch: the 18.3 JavaScriptCore exports no JSC_*
    # environment name at all, and the lone literal beside the sanitising-stack text is
    # unrelated. Setting it changes nothing, so the patch must not carry it.
    if "JavaScriptCoreUseJIT" in patch:
        raise ValueError("JavaScriptCoreUseJIT is dead configuration and must not appear in the patch")
    if patch.count('+    markHelperDebuggable(helperPID);') != 1:
        raise ValueError("expected exactly one markHelperDebuggable call")
    outside_launch = source.replace(LAUNCH_FUNCTION, "", 1)
    if outside_launch.count("cancelRegisteredPortListener()") != CANCEL_REFERENCES_OUTSIDE_LAUNCH:
        raise ValueError("unexpected cancelRegisteredPortListener() reference count outside launchWithRegisteredPort")


def check_helper(patch):
    hunks = patched_hunks(patch)
    check_function(hunks, HELPER_FUNCTION)
    check_anchored_block(patch, HELPER_LISTENER_BLOCK)


def check_xpc_main(patch):
    check_function(patched_hunks(patch), XPC_MAIN_RUN_LOOP)
    check_anchored_block(patch, NAMED_LISTENER_RUN_LOOP)


def check_regression(check, patch, description, replacements):
    for anchor, replacement in replacements:
        if patch.count(anchor) != 1:
            raise ValueError(f"expected one insertion anchor for regression case: {description}")
        patch = patch.replace(anchor, replacement, 1)
    try:
        check(patch)
    except ValueError as error:
        print(f"OK: regression rejected {description} ({error})")
        return
    raise ValueError(f"regression accepted: {description}")


def check_regressions(ui_patch, helper_patch):
    # f21c874 re-anchored the registered-port hunk, so the old `serviceName` context lines are
    # gone. The property under test is unchanged: an `if (false)` that spans the registered-port
    # selection and the named-XPC fallback leaves neither path reachable. The mutation is applied
    # to the hunk as it now stands, opening before the guard and closing before the function's
    # final `#endif`, so it is a well-formed edit of the current patch rather than of the old one.
    launch_guard = "+#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)\n+    // Registered-port spawn is the default"
    launch_tail = "     finishLaunchingProcess(name);\n #endif\n }"
    check_regression(check_ui, ui_patch, "if (false) wrapping registered-port selection and named-XPC fallback", [
        (launch_guard, "+    if (false) {\n" + launch_guard),
        (launch_tail, "     finishLaunchingProcess(name);\n+    }\n #endif\n }"),
    ])
    spawn_failure = "+    if (auto error = spawnHelperWithRegisteredPort(helperPID, name, listenerPort)) {\n"
    restore_port = "+        *endpointPort = placeholderPort;"
    cleanup_opening = "+void ProcessLauncher::cancelRegisteredPortListener()\n+{\n"
    spawn_cancel = (spawn_failure
                    + '+        RELEASE_LOG_ERROR(IPC, "Could not spawn %s with a registered port: %s", name.characters(), strerror(error));\n')
    cancel_line = "+        cancelRegisteredPortListener();\n"
    resume = "+    xpc_connection_resume(m_registeredPortListener.get());\n"
    child_exit_resume = "+    dispatch_resume(childExitSource.get());\n"
    check_regression(check_ui, ui_patch, "cancel and release on failure before resume", [
        (resume, ""),
        (child_exit_resume, child_exit_resume + resume),
    ])
    check_regression(check_ui, ui_patch, "resume again on success", [
        (child_exit_resume, child_exit_resume + resume),
    ])
    handler = "+    xpc_connection_set_event_handler(m_registeredPortListener.get(), ^(xpc_object_t event) {\n"
    check_regression(check_ui, ui_patch, "resume before setting the event handler", [
        (resume, ""),
        (handler, resume + handler),
    ])
    spawn_log = '+    RELEASE_LOG(IPC, "Spawning %s with a registered port", name.characters());\n'
    check_regression(check_ui, ui_patch, "JavaScriptCoreUseJIT reintroduced in the spawn environment", [
        (spawn_log, spawn_log + '+    char interpreterMode[] = "JavaScriptCoreUseJIT=0";\n'),
    ])
    mark_call = "+    markHelperDebuggable(helperPID);\n"
    check_regression(check_ui, ui_patch, "markHelperDebuggable call dropped", [
        (mark_call, ""),
    ])
    check_regression(check_ui, ui_patch, "markHelperDebuggable moved after the exit source is resumed", [
        (mark_call, ""),
        ("+    dispatch_resume(childExitSource.get());\n",
         "+    dispatch_resume(childExitSource.get());\n" + mark_call),
    ])
    for description, anchor, replacement in (
        ("if (false) at start of cancelRegisteredPortListener", cleanup_opening, cleanup_opening + "+    if (false)\n"),
        ("if (false) before spawn failure cancel", spawn_cancel, spawn_cancel + "+        if (false)\n"),
        ("seven-space indentation on spawn failure cancel", spawn_cancel + cancel_line, spawn_cancel + "+" + cancel_line[2:]),
        ("direct clearing of listener instead of cancelling", "+            launcher->cancelRegisteredPortListener();",
         "+            launcher->m_registeredPortListener = nullptr;"),
        *((statement, spawn_failure, f"{spawn_failure}+        {statement}\n") for statement in (
            "listener = nullptr;", "return true;", "auto escaped = WTFMove (listener);",
            "auto escaped = std::exchange(listener, nullptr);")),
    ):
        check_regression(check_ui, ui_patch, description, [(anchor, replacement)])
    listener_log = next(line for line in HELPER_LISTENER_BLOCK.splitlines() if "launchd listener" in line) + "\n"
    check_regression(check_helper, helper_patch, "dispatch_main in registered-port entry", [
        ("+        runXPCServiceMainRunLoop();", "+        dispatch_main();"),
    ])
    check_regression(check_helper, helper_patch, "return 0 before the helper's named listener log", [
        (listener_log, "+    return 0;\n" + listener_log),
    ])
    for statement in ("placeholder = nullptr;", "auto escaped = WTFMove(placeholder);"):
        check_regression(check_helper, helper_patch, statement,
                         [(restore_port, f"+        {statement}\n{restore_port}")])
    connect = "+        connection = adoptOSObject(xpc_connection_create_from_endpoint(endpoint.get()));"
    release = "+    for (mach_msg_type_number_t index = 0;"
    check_regression(check_helper, helper_patch, "goto releaseRegisteredPorts; with target label", [
        (connect, "+        goto releaseRegisteredPorts;\n" + connect),
        (release, "+    releaseRegisteredPorts:\n" + release),
    ])


def check_patch_sha256(content, expected, path, constant):
    actual = sha256(content).hexdigest()
    if actual != expected:
        raise ValueError(f"{path} does not match the bytes pinned in {Path(__file__).name}.\n"
                         f"  pinned   {constant} = \"{expected}\"\n"
                         f"  actual   {actual}\n"
                         f"If the edit to {path.name} was intended, set {constant} in "
                         f"{Path(__file__).resolve()} to the actual value and re-derive the golden "
                         f"text regions in that script to match; a digest that moves alone means the "
                         f"region constants were not reviewed.")


def check_hash_regression(helper_bytes):
    anchor = b" #else\n+    // The deb defaults"
    if helper_bytes.count(anchor) != 1:
        raise ValueError("expected one helper #else insertion anchor")
    mutated = helper_bytes.replace(anchor, b" #else\n+    return 0;\n+    // The deb defaults", 1)
    try:
        check_patch_sha256(mutated, HELPER_PATCH_SHA256, HELPER_PATCH, "HELPER_PATCH_SHA256")
    except ValueError as error:
        print(f"OK: regression rejected return 0 after helper #else ({str(error).splitlines()[0]})")
        return
    raise ValueError("regression accepted: return 0 after helper #else")


PINNED = (
    (UI_PATCH_SHA256, "UI_PATCH_SHA256", "patch"),
    (HELPER_PATCH_SHA256, "HELPER_PATCH_SHA256", "helper_patch"),
    (XPC_MAIN_PATCH_SHA256, "XPC_MAIN_PATCH_SHA256", "xpc_main_patch"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patch", nargs="?", type=Path, default=UI_PATCH)
    parser.add_argument("--helper-patch", type=Path, default=HELPER_PATCH)
    parser.add_argument("--xpc-main-patch", type=Path, default=XPC_MAIN_PATCH)
    args = parser.parse_args()
    paths = {"patch": args.patch, "helper_patch": args.helper_patch, "xpc_main_patch": args.xpc_main_patch}
    try:
        contents = {key: paths[key].read_bytes() for key in paths}
        for expected, constant, key in PINNED:
            check_patch_sha256(contents[key], expected, paths[key], constant)
        ui_patch, helper_patch, xpc_main_patch = (contents[key].decode("utf-8")
                                                  for key in ("patch", "helper_patch", "xpc_main_patch"))
        check_ui(ui_patch)
        check_helper(helper_patch)
        check_xpc_main(xpc_main_patch)
        check_regressions(ui_patch, helper_patch)
        check_regression(check_xpc_main, xpc_main_patch, "dispatch_main in named listener entry", [
            ("+    runXPCServiceMainRunLoop();", "+    dispatch_main();"),
        ])
        check_regression(check_xpc_main, xpc_main_patch, "dispatch_main in shared main-loop driver", [
            ("+    CFRunLoopRun();", "+    dispatch_main();"),
        ])
        check_hash_regression(contents["helper_patch"])
    except (OSError, ValueError) as error:
        print(f"FAIL: {args.patch}, {args.helper_patch}, {args.xpc_main_patch}: {error}\n\nResult: FAIL", file=sys.stderr)
        return 1
    print("OK: registered-port spawn is the default, with named XPC on opt-out or synchronous fallback")
    print("OK: UI and helper temporary XPC connections are cancelled before release")
    print("\nResult: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
