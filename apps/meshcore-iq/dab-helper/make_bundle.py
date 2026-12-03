"""Assemble tools/vendor/dab/windows-bundle: welle-cli.exe, DLLs, licences, sources.

python make_bundle.py <build bin dir> <MSYS2 mingw64 prefix> <bundle dir>
Downloads the MSYS2 source packages of faad2, mpg123 and lame (same versions
as the DLLs) into <bundle>/sources, next to the welle.io 2.7 sources and the
RadioMesh patch scripts.
"""
import re, shutil, sys, urllib.request
from pathlib import Path

here = Path(__file__).resolve().parent
bin_dir, prefix, bundle = (Path(a).resolve() for a in sys.argv[1:4])
vendor = prefix.parent
bundle.mkdir(parents=True, exist_ok=True)
sources = bundle / 'sources'
sources.mkdir(exist_ok=True)
for path in bin_dir.iterdir():
    if path.suffix in ('.exe', '.dll'):
        shutil.copy2(path, bundle / path.name)
shutil.copy2(vendor / 'welle.io-2.7/COPYING', bundle / 'COPYING-welle.io.txt')
shutil.copy2(vendor / 'welle.io-2.7/src/libs/COPYING.LGPL-2.1', bundle / 'COPYING-LGPL-2.1.txt')
mpg = prefix / 'share/licenses/mpg123/COPYING'
if mpg.is_file():
    shutil.copy2(mpg, bundle / 'COPYING-mpg123.txt')
shutil.copy2(here / 'README.txt', bundle / 'README.txt')
shutil.copy2(here / 'welle.io-2.7.tar.gz', sources / 'welle.io-2.7.tar.gz')
for name in ('prepare-dab.py', 'build_windows.py', 'xxd.py', 'make_bundle.py'):
    shutil.copy2(here / name, sources / name)
for package in vendor.glob('mingw-w64-x86_64-*.pkg.tar.zst'):
    match = re.fullmatch(r'mingw-w64-x86_64-(faad2|mpg123|lame)-(.+)-any\.pkg\.tar\.zst', package.name)
    if not match:
        continue
    name = f'mingw-w64-{match[1]}-{match[2]}.src.tar.zst'
    target = sources / name
    if not target.is_file():
        request = urllib.request.Request('https://repo.msys2.org/mingw/sources/' + name, headers={'User-Agent': 'RadioMesh-IQ-build'})
        with urllib.request.urlopen(request, timeout=120) as response:
            target.write_bytes(response.read())
    print(name, target.stat().st_size)
print('DAB_BUNDLE_OK', sorted(p.name for p in bundle.iterdir()))
