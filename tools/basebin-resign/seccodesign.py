#!/var/jb/usr/bin/python3
"""Resign a Mach-O the way Dopamine's resign_file() does.

Mirrors `.tmp/m254/codesign.m:94-140` (Dopamine's codesign.m) through the
Security.framework SPI:

  SecCodeSignerCreate(parameters, kSecCSDefaultFlags)
  SecStaticCodeCreateWithPathAndAttributes(fileURL, kSecCSDefaultFlags, NULL)
  SecCodeSignerAddSignatureWithErrors(signer, code, kSecCSDefaultFlags, NULL)

with the parameters dictionary

  kSecCodeSignerIdentity        = kCFNull        (ad-hoc, the "-" identity)
  kSecCodeSignerIdentifier      = <identifier>   when given
  kSecCodeSignerPreserveMetadata = kSecCSPreserveIdentifier
                                 | kSecCSPreserveRequirements
                                 | kSecCSPreserveEntitlements
                                 | kSecCSPreserveResourceRules   (0xf)
                                 when preserveMetadata is true

This is the CLI form of that call. It runs on the device against the system
Security.framework, which is the same framework Dopamine itself links.

usage: seccodesign.py <filePath> <identifier|-> <preserveMetadata:0|1>

`-` as the identifier means "do not pass kSecCodeSignerIdentifier".
Exit status follows resign_file(): 0 on success, 1 on a signing failure,
201 / 202 on the two creation failures.
"""
import ctypes
import sys

CF = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
SEC = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")

P = ctypes.c_void_p
CFIndex = ctypes.c_long
Boolean = ctypes.c_ubyte

kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt32Type = 3
kCFNumberSInt64Type = 4

CF.CFStringCreateWithCString.restype = P
CF.CFStringCreateWithCString.argtypes = [P, ctypes.c_char_p, ctypes.c_uint32]
CF.CFURLCreateWithFileSystemPath.restype = P
CF.CFURLCreateWithFileSystemPath.argtypes = [P, P, CFIndex, Boolean]
CF.CFDictionaryCreate.restype = P
CF.CFDictionaryCreate.argtypes = [P, ctypes.POINTER(P), ctypes.POINTER(P), CFIndex,
                                  ctypes.POINTER(P), ctypes.POINTER(P)]
CF.CFNumberCreate.restype = P
CF.CFNumberCreate.argtypes = [P, CFIndex, P]
CF.CFRelease.argtypes = [P]
CF.CFStringGetCString.argtypes = [P, ctypes.c_char_p, CFIndex, ctypes.c_uint32]

SEC.SecCodeSignerCreate.restype = ctypes.c_int32
SEC.SecCodeSignerCreate.argtypes = [P, ctypes.c_uint32, ctypes.POINTER(P)]
SEC.SecStaticCodeCreateWithPathAndAttributes.restype = ctypes.c_int32
SEC.SecStaticCodeCreateWithPathAndAttributes.argtypes = [P, ctypes.c_uint32, P, ctypes.POINTER(P)]
SEC.SecCodeSignerAddSignatureWithErrors.restype = ctypes.c_int32
SEC.SecCodeSignerAddSignatureWithErrors.argtypes = [P, P, ctypes.c_uint32, ctypes.POINTER(P)]
SEC.SecCopyErrorMessageString.restype = P
SEC.SecCopyErrorMessageString.argtypes = [ctypes.c_int32, P]

PRESERVE_METADATA_MASK = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3)


def signer_key(name):
    return ctypes.c_void_p.in_dll(SEC, name).value


def cfstring(text):
    return P(CF.CFStringCreateWithCString(None, text.encode(), kCFStringEncodingUTF8))


def cfnumber(value):
    return P(CF.CFNumberCreate(None, kCFNumberSInt64Type, ctypes.byref(ctypes.c_int64(value))))


def error_text(status):
    message = SEC.SecCopyErrorMessageString(status, None)
    if not message:
        return "no message"
    buf = ctypes.create_string_buffer(512)
    CF.CFStringGetCString(message, buf, 512, kCFStringEncodingUTF8)
    CF.CFRelease(message)
    return buf.value.decode("utf-8", "replace")


def main(argv):
    if len(argv) != 4:
        sys.stderr.write(__doc__)
        return 2
    path = argv[1]
    identifier = None if argv[2] == "-" else argv[2]
    preserve_metadata = argv[3] == "1"

    keys = [P(signer_key("kSecCodeSignerIdentity"))]
    values = [P(ctypes.c_void_p.in_dll(CF, "kCFNull").value)]

    if preserve_metadata:
        keys.append(P(signer_key("kSecCodeSignerPreserveMetadata")))
        values.append(cfnumber(PRESERVE_METADATA_MASK))
    if identifier:
        keys.append(P(signer_key("kSecCodeSignerIdentifier")))
        values.append(cfstring(identifier))

    key_array = (P * len(keys))(*keys)
    value_array = (P * len(values))(*values)
    parameters = P(CF.CFDictionaryCreate(None, key_array, value_array, len(keys), None, None))

    file_url = P(CF.CFURLCreateWithFileSystemPath(
        None, cfstring(path), 0, False))

    signer = P()
    status = SEC.SecCodeSignerCreate(parameters, 0, ctypes.byref(signer))
    print("SecCodeSignerCreate status=%d (%s)" % (status, error_text(status) if status else "ok"))
    if status:
        return 201

    code = P()
    status = SEC.SecStaticCodeCreateWithPathAndAttributes(file_url, 0, None, ctypes.byref(code))
    print("SecStaticCodeCreateWithPathAndAttributes status=%d (%s)"
          % (status, error_text(status) if status else "ok"))
    if status:
        return 202

    cf_error = P()
    status = SEC.SecCodeSignerAddSignatureWithErrors(signer, code, 0, ctypes.byref(cf_error))
    print("SecCodeSignerAddSignatureWithErrors status=%d (%s)"
          % (status, error_text(status) if status else "ok"))
    if status:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
