"""Build welle-cli (welle.io 2.7) for RadioMesh IQ on Windows.

python build_windows.py <work dir> <MinGW-w64 GCC 13.1 root> <MSYS2 mingw64 prefix with faad2, mpg123, lame>

Only welle-cli is built (no Qt GUI), with KISS FFT, the rtl_tcp/raw-file
inputs and the RadioMesh "pcm" output.  Result: <work>/bin.
"""
import os, shutil, subprocess, sys, tarfile
from pathlib import Path

here = Path(__file__).resolve().parent
work, mingw, prefix = (Path(a).resolve() for a in sys.argv[1:4])
work.mkdir(parents=True, exist_ok=True)
cmake = os.environ.get('CMAKE', 'cmake'); ninja = os.environ.get('NINJA', 'ninja')
env = dict(os.environ, PATH=f'{mingw / "bin"};{prefix / "bin"};' + os.environ['PATH'])


def run(*args, **kw):
    print('>', ' '.join(map(str, args)), flush=True)
    subprocess.run([str(a) for a in args], check=True, env=env, **kw)


source = work / 'welle.io-2.7'
if not source.exists():
    with tarfile.open(here / 'welle.io-2.7.tar.gz') as t:
        t.extractall(work)
run(sys.executable, here / 'prepare-dab.py', source)
xxd = work / 'xxd.cmd'
xxd.write_text(f'@"{sys.executable}" "{here / "xxd.py"}" %*\r\n', encoding='ascii')
inc, lib = (prefix / 'include').as_posix(), (prefix / 'lib').as_posix()
build = work / 'build'
run(cmake, '-S', source, '-B', build, '-G', 'Ninja', f'-DCMAKE_MAKE_PROGRAM={ninja}',
    f'-DCMAKE_C_COMPILER={(mingw / "bin/gcc.exe").as_posix()}', f'-DCMAKE_CXX_COMPILER={(mingw / "bin/g++.exe").as_posix()}',
    '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_POLICY_VERSION_MINIMUM=3.5', '-DBUILD_WELLE_IO=OFF', '-DBUILD_WELLE_CLI=ON', '-DKISS_FFT=ON',
    '-DRTLSDR=OFF', '-DAIRSPY=OFF', '-DSOAPYSDR=OFF', '-DFLAC=OFF',
    f'-DRESOURCE_COMPILER={xxd.as_posix()}',
    f'-DFAAD_INCLUDE_DIR={inc}', f'-DFAAD_LIBRARY={lib}/libfaad.dll.a',
    f'-DMPG123_INCLUDE_DIR={inc}', f'-DMPG123_LIBRARIES={lib}/libmpg123.dll.a',
    f'-DLAME_INCLUDE_DIRS={inc}', f'-DLAME_LIBRARIES={lib}/libmp3lame.dll.a',
    '-DCMAKE_EXE_LINKER_FLAGS=-static-libgcc -static-libstdc++')
run(cmake, '--build', build, '--parallel', '6', '--target', 'welle-cli')
out = work / 'bin'
out.mkdir(exist_ok=True)
shutil.copy2(build / 'welle-cli.exe', out)
run(mingw / 'bin/strip.exe', out / 'welle-cli.exe')   # welle.io builds with -g
for name in ('libfaad-2.dll', 'libmpg123-0.dll', 'libmp3lame-0.dll'):
    shutil.copy2(prefix / 'bin' / name, out)
shutil.copy2(mingw / 'bin/libwinpthread-1.dll', out)
subprocess.run([str(out / 'welle-cli.exe'), '-v'], env=env)
print('BUILD_DAB_OK', flush=True)
