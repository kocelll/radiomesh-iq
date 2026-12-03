param(
    [Parameter(Mandatory)][string]$Work,
    [Parameter(Mandatory)][string]$MinGW,
    [Parameter(Mandatory)][string]$Ucrt64,
    [string]$Python = 'python',
    [string]$CMake = 'cmake',
    [string]$Ninja = 'ninja'
)
$ErrorActionPreference = 'Stop'
$null = New-Item -ItemType Directory -Force -Path $Work
$Work = (Resolve-Path -LiteralPath $Work).Path.Replace('\','/')
$MinGW = (Resolve-Path -LiteralPath $MinGW).Path.Replace('\','/')
$Ucrt64 = (Resolve-Path -LiteralPath $Ucrt64).Path.Replace('\','/')
$Ninja = (Get-Command $Ninja).Source
$env:PATH = "$MinGW/bin;$Ucrt64/bin;$env:PATH"
$lib = "$MinGW/x86_64-w64-mingw32/lib"
$flags = @('-G','Ninja',"-DCMAKE_MAKE_PROGRAM=$Ninja","-DCMAKE_C_COMPILER=$MinGW/bin/gcc.exe", "-DLIBM=$lib/libm.a",'-DCMAKE_BUILD_TYPE=Release')

function Invoke-BuildStep($Executable, $Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE) { throw "Build failed ($LASTEXITCODE): $Executable" }
}

Invoke-BuildStep 'tar.exe' @('-xf',"$PSScriptRoot/libacars-v2.2.1.tar.gz",'-C',$Work)
Invoke-BuildStep 'tar.exe' @('-xf',"$PSScriptRoot/dumpvdl2-v2.7.0.tar.gz",'-C',$Work)
Invoke-BuildStep $CMake (@('-S',"$Work/libacars-2.2.1",'-B',"$Work/acars", "-DCMAKE_INSTALL_PREFIX=$Work/sdk", '-DCMAKE_INSTALL_LIBDIR=lib','-DZLIB=OFF','-DLIBXML2=OFF','-DJANSSON=OFF')+$flags)
Invoke-BuildStep $CMake @('--build',"$Work/acars",'--parallel','6')
Invoke-BuildStep $CMake @('-P',"$Work/acars/libacars/cmake_install.cmake")
Invoke-BuildStep $Python @("$PSScriptRoot/prepare-windows.py","$Work/dumpvdl2-2.7.0")
$env:PKG_CONFIG_PATH = "$Ucrt64/lib/pkgconfig;$Work/sdk/lib/pkgconfig"
$compat = "$Work/dumpvdl2-2.7.0/src/radiomesh-win.h"
Invoke-BuildStep $CMake (@('-S',"$Work/dumpvdl2-2.7.0",'-B',"$Work/vdl2", "-DLIBPTHREAD=$lib/libpthread.a",
    "-DPKG_CONFIG_EXECUTABLE=$Ucrt64/bin/pkgconf.exe", "-DCMAKE_C_FLAGS=-include `"$compat`" -mno-ms-bitfields",
    '-DRTLSDR=OFF','-DMIRISDR=OFF','-DSDRPLAY=OFF','-DSDRPLAY3=OFF','-DSOAPYSDR=OFF',
    '-DETSY_STATSD=OFF','-DSQLITE=OFF','-DZMQ=OFF','-DRAW_BINARY_FORMAT=OFF')+$flags)
Invoke-BuildStep $CMake @('--build',"$Work/vdl2",'--parallel','6')
$target = New-Item -ItemType Directory -Path "$Work/bin" -Force
Copy-Item -LiteralPath "$Work/vdl2/src/dumpvdl2.exe","$Work/acars/libacars/libacars-2.dll","$MinGW/bin/libwinpthread-1.dll" -Destination $target.FullName
foreach ($name in @('libglib-2.0-0.dll','libpcre2-8-0.dll','libintl-8.dll','libiconv-2.dll')) {
    Copy-Item -LiteralPath "$Ucrt64/bin/$name" -Destination $target.FullName
}
Invoke-BuildStep "$Work/bin/dumpvdl2.exe" @('--version')
