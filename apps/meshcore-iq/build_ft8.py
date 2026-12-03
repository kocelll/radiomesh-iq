"""Compile bundled MIT decoder sources on Linux/macOS, no transmission tools."""
from pathlib import Path
import subprocess,shutil,sys
here=Path(__file__).resolve().parent;source=here/'ft8/source'
cc=shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
if not cc:raise SystemExit('Zainstaluj kompilator C: Linux build-essential, macOS xcode-select --install.')
files=[source/'demo/decode_ft8.c']
for part in ('ft8','common','fft'):files+=sorted((source/part).glob('*.c'))
subprocess.run([cc,'-O3','-I'+str(source),'-include',str(source/'radiomesh-compat.h'),*[str(p) for p in files],'-lm','-o',str(here/'ft8/decode_ft8')],check=True)
print('FT8_BUILD_OK',here/'ft8/decode_ft8')
