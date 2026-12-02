/*
 * seccodesign - resign a Mach-O the way Dopamine's resign_file() does.
 *
 * Dopamine's basebin generation signs /var/jb/basebin/gen/dyld with the
 * Security.framework code-signing SPI instead of ldid, because the two produce
 * different signature bodies for the same image (ldid: 7744 bytes, this path:
 * 25600). This program is the same call compiled as a CLI so the difference can
 * be reproduced and measured off the device.
 *
 * The call sequence and the parameters dictionary come from Dopamine's
 * codesign.m resign_file(): SecCodeSignerCreate with
 * kSecCodeSignerIdentity = kCFNull (ad-hoc) and an optional
 * kSecCodeSignerPreserveMetadata mask, then SecStaticCodeCreateWithPathAndAttributes,
 * then SecCodeSignerAddSignatureWithErrors.
 *
 * The SPI is not in the public iPhoneOS SDK headers, so the declarations are
 * written out here - the same approach codesign.m takes.
 *
 *   seccodesign <filePath> <identifier|-> <preserveMetadata:0|1>
 *
 * `-` as the identifier leaves kSecCodeSignerIdentifier out of the parameters.
 * Exit status is this tool's own mapping: 0 ok, 1 signing failure, 2 usage,
 * 201/202 creation failures. resign_file() itself returns 0/201/202/203, and
 * 200 when signing fails.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct CF_BRIDGED_TYPE(id) __SecCode const *SecStaticCodeRef;
typedef struct __SecCodeSigner *SecCodeSignerRef;

typedef uint32_t SecCSFlags;
typedef uint32_t SecPreserveFlags;

enum {
	kSecCSDefaultFlags = 0,
	kSecCSPreserveIdentifier = 1 << 0,
	kSecCSPreserveRequirements = 1 << 1,
	kSecCSPreserveEntitlements = 1 << 2,
	kSecCSPreserveResourceRules = 1 << 3,
};

extern const CFStringRef kSecCodeSignerIdentity;
extern const CFStringRef kSecCodeSignerIdentifier;
extern const CFStringRef kSecCodeSignerPreserveMetadata;

OSStatus SecCodeSignerCreate(CFDictionaryRef parameters, SecCSFlags flags, SecCodeSignerRef *signer);
OSStatus SecStaticCodeCreateWithPathAndAttributes(CFURLRef path, SecCSFlags flags, CFDictionaryRef attributes,
                                                 SecStaticCodeRef *staticCode);
OSStatus SecCodeSignerAddSignatureWithErrors(SecCodeSignerRef signer, SecStaticCodeRef code, SecCSFlags flags,
                                            CFErrorRef *errors);
CFStringRef SecCopyErrorMessageString(OSStatus status, void *reserved);

static void print_status(const char *step, OSStatus status)
{
	if (status == 0) {
		printf("%s status=0 (ok)\n", step);
		return;
	}
	CFStringRef message = SecCopyErrorMessageString(status, NULL);
	char buffer[512] = {0};
	if (message) {
		CFStringGetCString(message, buffer, sizeof(buffer), kCFStringEncodingUTF8);
		CFRelease(message);
	}
	printf("%s status=%d (%s)\n", step, (int)status, buffer[0] ? buffer : "no message");
}

int main(int argc, char **argv)
{
	if (argc != 4) {
		fprintf(stderr, "usage: %s <filePath> <identifier|-> <preserveMetadata:0|1>\n", argv[0]);
		return 2;
	}
	const char *path = argv[1];
	const char *identifier = strcmp(argv[2], "-") == 0 ? NULL : argv[2];
	int preserve_metadata = strcmp(argv[3], "1") == 0;

	CFStringRef path_string = CFStringCreateWithCString(NULL, path, kCFStringEncodingUTF8);
	CFURLRef file_url = CFURLCreateWithFileSystemPath(NULL, path_string, kCFURLPOSIXPathStyle, false);
	CFRelease(path_string);

	CFMutableDictionaryRef parameters = CFDictionaryCreateMutable(NULL, 0, &kCFCopyStringDictionaryKeyCallBacks,
	                                                             &kCFTypeDictionaryValueCallBacks);
	CFDictionarySetValue(parameters, kSecCodeSignerIdentity, kCFNull);
	if (preserve_metadata) {
		SecPreserveFlags mask = kSecCSPreserveIdentifier | kSecCSPreserveRequirements |
		                        kSecCSPreserveEntitlements | kSecCSPreserveResourceRules;
		CFNumberRef mask_value = CFNumberCreate(NULL, kCFNumberSInt32Type, &mask);
		CFDictionarySetValue(parameters, kSecCodeSignerPreserveMetadata, mask_value);
		CFRelease(mask_value);
	}
	if (identifier) {
		CFStringRef identifier_string = CFStringCreateWithCString(NULL, identifier, kCFStringEncodingUTF8);
		CFDictionarySetValue(parameters, kSecCodeSignerIdentifier, identifier_string);
		CFRelease(identifier_string);
	}

	SecCodeSignerRef signer = NULL;
	OSStatus status = SecCodeSignerCreate(parameters, kSecCSDefaultFlags, &signer);
	print_status("SecCodeSignerCreate", status);
	CFRelease(parameters);
	if (status != 0) {
		CFRelease(file_url);
		return 201;
	}

	SecStaticCodeRef code = NULL;
	status = SecStaticCodeCreateWithPathAndAttributes(file_url, kSecCSDefaultFlags, NULL, &code);
	print_status("SecStaticCodeCreateWithPathAndAttributes", status);
	CFRelease(file_url);
	if (status != 0) {
		CFRelease(signer);
		return 202;
	}

	CFErrorRef error = NULL;
	status = SecCodeSignerAddSignatureWithErrors(signer, code, kSecCSDefaultFlags, &error);
	print_status("SecCodeSignerAddSignatureWithErrors", status);
	CFRelease(code);
	CFRelease(signer);
	if (status != 0) {
		if (error) {
			CFStringRef description = CFErrorCopyDescription(error);
			char buffer[512] = {0};
			CFStringGetCString(description, buffer, sizeof(buffer), kCFStringEncodingUTF8);
			printf("CFError: %s\n", buffer);
			CFRelease(description);
			CFRelease(error);
		}
		return 1;
	}
	return 0;
}
