"""Prepare the dumpvdl2 2.7.0 local-pipe build for MinGW."""
from pathlib import Path
import sys


source = Path(sys.argv[1]) / 'src'


def replace(file, old, new):
    path = source / file
    text = path.read_text(encoding='utf-8')
    if new and new in text:
        return
    if old not in text:
        raise RuntimeError(f'{file}: expected upstream code missing')
    path.write_text(text.replace(old, new, 1), encoding='utf-8')


replace('CMakeLists.txt', 'message(FATAL_ERROR "Required function sincosf() is unavailable")',
        'set(SINCOSF "radiomesh_sincosf")')
replace('CMakeLists.txt', '\toutput-udp.c', '\t# Windows build exposes only local file/pipe output.')
replace('CMakeLists.txt', '\t${dumpvdl2_extra_libs}\n)', '\t${dumpvdl2_extra_libs}\n\tws2_32\n)')
replace('dumpvdl2.c', 'static void setup_signals() {',
        'static void setup_signals() {\n#if defined(_WIN32)\n'
        '\t_setmode(_fileno(stdin), _O_BINARY);\n\t_setmode(_fileno(stdout), _O_BINARY);\n#else')
replace('dumpvdl2.c', '\tsigaction(SIGTERM, &sigact, NULL);', '\tsigaction(SIGTERM, &sigact, NULL);\n#endif')
replace('dumpvdl2.c', 'fopen(path, "r")', 'fopen(path, "rb")')
for file in ('idrp.c', 'output-file.c'):
    replace(file, '#include <arpa/inet.h>', '#include <winsock2.h>')
replace('output-common.c', '&out_DEF_udp,', '/* Windows local pipe build: UDP output excluded. */')

compat = source / 'radiomesh-win.h'
compat.write_text('''#ifndef RADIOMESH_WIN_H
#define RADIOMESH_WIN_H
#include <fcntl.h>
#include <io.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static inline char *radiomesh_strsep(char **string, const char *delimiters) {
    char *part = *string;
    if (!part) return NULL;
    char *end = part + strcspn(part, delimiters);
    *string = *end ? end + 1 : NULL;
    *end = '\\0';
    return part;
}
#define strsep radiomesh_strsep

static inline char *radiomesh_strndup(const char *text, size_t maximum) {
    size_t len = 0;
    while (len < maximum && text[len]) ++len;
    char *copy = malloc(len + 1);
    if (!copy) return NULL;
    memcpy(copy, text, len);
    copy[len] = '\\0';
    return copy;
}
#define strndup radiomesh_strndup

static inline struct tm *radiomesh_localtime_r(const time_t *stamp, struct tm *output) {
    return localtime_s(output, stamp) ? NULL : output;
}
static inline struct tm *radiomesh_gmtime_r(const time_t *stamp, struct tm *output) {
    return gmtime_s(output, stamp) ? NULL : output;
}
#define localtime_r radiomesh_localtime_r
#define gmtime_r radiomesh_gmtime_r

static inline void radiomesh_sincosf(float angle, float *sine, float *cosine) {
    *sine = sinf(angle);
    *cosine = cosf(angle);
}
#endif
''', encoding='ascii')
