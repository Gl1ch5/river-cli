# River CLI | Windows PowerShell 5.1+ or PowerShell 7
[CmdletBinding()]
param(
    [switch] $NoPythonInstall,
    [switch] $NoPath
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'On Linux or Termux use sh install.sh.' }

$source = Join-Path $PSScriptRoot 'release\cli.py'
$checksum = Join-Path $PSScriptRoot 'release\SHA256.txt'
if (-not (Test-Path -LiteralPath $source -PathType Leaf) -or
    -not (Test-Path -LiteralPath $checksum -PathType Leaf)) {
    throw 'Extract the complete archive, including release/, before installing.'
}
$expected = ((Get-Content -LiteralPath $checksum -TotalCount 1) -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
if ($actual -ne $expected) { throw 'River SHA-256 mismatch.' }

function Find-RiverPython {
    $choices = @()
    foreach ($name in @('py.exe','python.exe','python3.exe')) {
        $choices += @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notmatch '\\Microsoft\\WindowsApps\\python3?\.exe$' } |
            ForEach-Object { $_.Source })
    }
    $folder = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    if (Test-Path -LiteralPath $folder) {
        $choices += @(Get-ChildItem -LiteralPath $folder -Directory -Filter 'Python3*' |
            Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'python.exe' })
    }
    foreach ($exe in ($choices | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
        $opt = @()
        if ([IO.Path]::GetFileName($exe) -ieq 'py.exe') { $opt += '-3' }
        $opt += @('-I','-c','import sys; sys.exit(sys.version_info < (3,10))')
        try {
            & $exe @opt 2>$null
            if ($LASTEXITCODE -eq 0) { return $exe }
        } catch { continue }
    }
    return $null
}

$python = Find-RiverPython
if (-not $python) {
    if ($NoPythonInstall -or -not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'Install Python 3.10+ from python.org and run this installer again.'
    }
    Write-Host 'Python 3.10+ not found. Installing Python 3.12 for this user with WinGet.'
    & winget.exe install --id Python.Python.3.12 --exact --source winget --scope user
    if ($LASTEXITCODE -ne 0) { throw 'WinGet did not finish. Check its output.' }
    $python = Find-RiverPython
    if (-not $python) { throw 'Open a new PowerShell and run the installer again.' }
}
$prefix = @()
if ([IO.Path]::GetFileName($python) -ieq 'py.exe') { $prefix += '-3' }
& $python @prefix -I $source --version
if ($LASTEXITCODE -ne 0) { throw 'The packaged cli.py did not start.' }

$root = Join-Path $env:LOCALAPPDATA 'Programs\RiverCLI'
$bin = Join-Path $root 'bin'
$target = Join-Path $root 'cli.py'
$launcher = Join-Path $bin 'river.cmd'
if ($bin.Contains(';')) { throw 'Unsupported semicolon in installation path.' }
[void][IO.Directory]::CreateDirectory($bin)

function Assert-RiverFile([string]$Path,[string]$Marker) {
    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -LiteralPath $Path -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            -not ((Get-Content -LiteralPath $Path -TotalCount 4) -contains $Marker)) {
            throw ('Refusing to overwrite an unrelated file: ' + $Path)
        }
    }
}
Assert-RiverFile $target '# River CLI | standalone build'
Assert-RiverFile $launcher 'rem River CLI launcher'

# Keep cmd text ASCII even for non-Latin user names. Python install roots are
# represented by their Windows variables; do not resolve python from project cwd.
$cmdPython = $python.Replace('%','%%')
foreach ($key in @('LOCALAPPDATA','USERPROFILE','ProgramFiles','SystemRoot')) {
    $folder = [Environment]::GetEnvironmentVariable($key)
    if ($folder -and $python.StartsWith(($folder + '\'), [StringComparison]::OrdinalIgnoreCase)) {
        $cmdPython = '%' + $key + '%' + $python.Substring($folder.Length).Replace('%','%%')
        break
    }
}
if ($cmdPython -match '[^\x20-\x7e]') {
    throw 'A custom Python path needs non-ASCII characters. Use a standard per-user Python installation or run cli.py manually.'
}
$line = '"' + $cmdPython + '" ' + ($prefix -join ' ') + ' -X utf8 "%~dp0..\cli.py" %*'
$text = @('@echo off','rem River CLI launcher','setlocal DisableDelayedExpansion',$line,'exit /b %errorlevel%','') -join [Environment]::NewLine

function Install-RiverFile([string]$Destination,[byte[]]$Bytes) {
    $tmp = $Destination + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllBytes($tmp,$Bytes)
        if ([IO.File]::Exists($Destination)) { [IO.File]::Replace($tmp,$Destination,$null) }
        else { [IO.File]::Move($tmp,$Destination) }
    }
    finally { if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) } }
}
Install-RiverFile $target ([IO.File]::ReadAllBytes($source))
Install-RiverFile $launcher ([Text.Encoding]::ASCII.GetBytes($text))
& $launcher --version
if ($LASTEXITCODE -ne 0) { throw 'River launcher check failed.' }

function With-RiverPath([string]$Old,[string]$BinDir) {
    foreach ($segment in ($Old -split ';')) {
        $pathItem = [Environment]::ExpandEnvironmentVariables($segment.Trim().Trim('"')).TrimEnd('\')
        if ($pathItem -ieq $BinDir) { return $Old }
    }
    if ([string]::IsNullOrWhiteSpace($Old)) { return $BinDir }
    return $Old.TrimEnd(';') + ';' + $BinDir
}
if (-not $NoPath) {
    $old = [Environment]::GetEnvironmentVariable('Path','User')
    $new = With-RiverPath $old $bin
    if ($new -cne $old) { [Environment]::SetEnvironmentVariable('Path',$new,'User') }
    $env:Path = With-RiverPath $env:Path $bin
    Write-Host 'Ready. If this shell cannot find river, open a fresh terminal.'
}
Write-Host ('Installed: ' + $launcher)
Write-Host 'Try: river --demo --details'
