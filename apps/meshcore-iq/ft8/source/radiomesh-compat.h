/* Declare POSIX stpcpy explicitly for MinGW; implementation is in its CRT. */
#include <string.h>
extern char *stpcpy(char *restrict dst, const char *restrict src);
