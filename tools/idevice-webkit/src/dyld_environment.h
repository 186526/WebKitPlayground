#ifndef IDEVICE_WEBKIT_DYLD_ENVIRONMENT_H
#define IDEVICE_WEBKIT_DYLD_ENVIRONMENT_H

#include "types.h"

/* The dyld search-path variables of this process, read and never written, plus
   the WebKit image this process has loaded. Together they answer the question a
   device run leaves open after the registered-port spawn change: which
   generation of WebKit the UI process itself is running on.

   M269 measured that the /var/jb .xpc stubs close their own dependency
   closure: each carries two LC_RPATH entries and four LC_DYLD_ENVIRONMENT
   entries, and names its framework as @rpath/WebKit.framework/WebKit. Nothing
   in that chain reads an inherited search-path variable, so the tweak must not
   write one; an earlier version of this file did, and that was removed. What
   remains is the reading, because a report that says «the UI process holds
   /System/Library/Frameworks/WebKit.framework/WebKit» is the input the next
   step needs, while a variable the tweak wrote would only describe its own
   intent. */

#define dyld_environment_capacity 320

/* The four names the 18.x launcher and xpc_spawn consult. They are kept in this
   order so the report reads framework, framework, library, library, which is
   how the payload's LC_DYLD_ENVIRONMENT list is written. */

#define dyld_environment_variable_count 4

typedef struct dyld_environment_result {
  /* The four values as getenv answers them now. An empty string is a variable
     the process does not carry, which is the shape a host started by launchd
     has, and is itself a reading rather than a failure. */
  char value[dyld_environment_variable_count][dyld_environment_capacity];
  /* dyld's own names for every WebKit image this process holds, taken from the
     tail of each image path and written in table order, separated by a space.
     Two entries are the shape a process has when a /System and a /var/jb copy
     are both loaded; which one a lookup resolves is not decided by this order,
     so the field lists them rather than choosing. Empty when no image ends in
     that path, which is the shape of a UI process that has not asked for WebKit
     yet. */
  char loaded_web_kit_path[dyld_environment_capacity];
} dyld_environment_result;

/* Reads the four variables and scans the image table for WebKit. Writes
   nothing to the environment. */

void dyld_environment_read(dyld_environment_result *result);

#endif
