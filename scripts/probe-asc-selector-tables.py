#!/usr/bin/env python3
"""Dump the Objective-C method tables of the AuthenticationServicesCore classes this check relies on.

Run it on the device, not on the host, because the answer is a property of the installed OS:

  scp scripts/probe-asc-selector-tables.py mobile@<device>:/tmp/
  ssh mobile@<device> 'env -u DYLD_INSERT_LIBRARIES -u DYLD_FRAMEWORK_PATH -u DYLD_LIBRARY_PATH \
    /var/jb/usr/bin/python3 /tmp/probe-asc-selector-tables.py' > sgs.tsv

The output is one record per line, tab separated, sorted:

  C<TAB>className
  M<TAB>className<TAB>selector<TAB>typeEncoding

Only methods the class itself implements are listed; the superclass chain is walked but its entries
are dropped, because an inherited NSObject method says nothing about whether the class answers a
selector. Every class is walked along that chain so that a selector a 16.x class inherits still
counts as present.

The classes live in /System/Library/PrivateFrameworks/AuthenticationServicesCore.framework,
which is not linked into python3, so each is dlopen'd before the runtime is asked. Without that,
objc_getClass returns NULL and every class reads as absent.

This is the probe behind the table embedded in scripts/check-asc-selector-guards.py; re-run it after
an OS update and diff against that table to see whether the guards still have work to do.
"""
import ctypes
import sys

FRAMEWORKS = (
    "/System/Library/PrivateFrameworks/AuthenticationServicesCore.framework/AuthenticationServicesCore",
    "/System/Library/Frameworks/AuthenticationServices.framework/AuthenticationServices",
)

CLASSES = (
    "ASCPublicKeyCredentialAssertionOptions",
    "ASCPublicKeyCredentialCreationOptions",
    "ASCCredentialRequestContext",
    "ASCSecurityKeyPublicKeyCredentialLoginChoice",
    "ASCPlatformPublicKeyCredentialLoginChoice",
    "ASCAppleIDCredential",
)


def bind():
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    signatures = {
        "objc_getClass": (ctypes.c_void_p, [ctypes.c_char_p]),
        "class_copyMethodList": (ctypes.c_void_p, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]),
        "method_getName": (ctypes.c_void_p, [ctypes.c_void_p]),
        "method_getTypeEncoding": (ctypes.c_char_p, [ctypes.c_void_p]),
        "sel_getName": (ctypes.c_char_p, [ctypes.c_void_p]),
        "class_getSuperclass": (ctypes.c_void_p, [ctypes.c_void_p]),
        "class_getName": (ctypes.c_char_p, [ctypes.c_void_p]),
    }
    for name, (restype, argtypes) in signatures.items():
        function = getattr(objc, name)
        function.restype = restype
        function.argtypes = argtypes
    return objc


def load_frameworks():
    dl = ctypes.CDLL(None)
    dl.dlopen.restype = ctypes.c_void_p
    dl.dlopen.argtypes = [ctypes.c_char_p, ctypes.c_int]
    RTLD_NOW = 2
    for path in FRAMEWORKS:
        if not dl.dlopen(path.encode(), RTLD_NOW):
            print("could not load %s" % path, file=sys.stderr)


def own_methods(objc, cls):
    free = ctypes.CDLL(None).free
    free.argtypes = [ctypes.c_void_p]
    count = ctypes.c_uint(0)
    pointer = objc.class_copyMethodList(cls, ctypes.byref(count))
    if not pointer:
        return []
    methods = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))
    out = []
    for index in range(count.value):
        selector = objc.sel_getName(objc.method_getName(methods[index]))
        encoding = objc.method_getTypeEncoding(methods[index]) or b""
        out.append((selector.decode("utf8", "replace"), encoding.decode("utf8", "replace")))
    free(pointer)
    return out


def main():
    load_frameworks()
    objc = bind()
    for name in CLASSES:
        cls = objc.objc_getClass(name.encode())
        if not cls:
            print("C\t%s\tABSENT" % name)
            continue
        print("C\t%s" % name)
        seen = set()
        current = cls
        while current:
            owner = objc.class_getName(current).decode("utf8", "replace")
            for selector, encoding in own_methods(objc, current):
                if selector in seen:
                    continue
                seen.add(selector)
                if owner == name:
                    print("M\t%s\t%s\t%s" % (name, selector, encoding))
            current = objc.class_getSuperclass(current)
    return 0


if __name__ == "__main__":
    sys.exit(main())
