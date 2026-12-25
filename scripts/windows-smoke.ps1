<#
.SYNOPSIS
    Personal Anime Tracker - Windows smoke test, Gate A (Task 8) + Gate B (Task 10).

.DESCRIPTION
    Hermetic dual-boot gate: stages a copy of the project under %TEMP%,
    installs it with `uv tool install --force`, builds a temp media
    library, starts the Flask app on 127.0.0.1 on a test port (via a
    generated runner using app.create_app), and exercises the HTTP API:
    health, picker drives, library empty-then-after-fixture, watched
    marker, and player launches against a stub exe whose path contains
    spaces (argv logging). Also asserts the default state dirs resolve
    under %APPDATA%, and (optionally, warn-only) that a live AniList
    search answers. Writes a transcript to windows-smoke.log beside
    this script.

    Gate B (Task 10) extensions, all still hermetic:
      * `anime-tracker --version` answers from the installed tool.
      * Playback argv through stub exes: the spaced custom player path
        (HTTP, Gate A) plus a unicode/space episode path, and an
        Explorer-reveal launch (`explorer.exe /select, <file>` as
        separate argv elements) captured by a copy of the stub exe
        named explorer.exe placed first on PATH for a Python probe.
      * Cross-volume entry move between two temp roots on different
        drives when a second ready drive exists (otherwise
        skip-with-note): source gone, destination + 1.txt intact.
      * Reinstall (`uv tool install --force` on the staged copy --
        `uv tool upgrade` has no `--force` and resolves from an index
        rather than the local staging dir) preserves app-data state:
        a settings file seeded under a sandbox %APPDATA% keeps the
        same SHA256 hash and still loads after reinstall.

    Nothing here touches a real library or the real app-data dirs:
    config/data are redirected under %TEMP% via the env overrides, and
    the Gate B %APPDATA% probe uses a sandbox %APPDATA% under %TEMP%.

.PARAMETER Port
    Test port for the loopback server (default 18765).

.PARAMETER SkipAniList
    Skip the optional live AniList connectivity check.
#>
param(
    [int]$Port = 18765,
    [switch]$SkipAniList
)

$ErrorActionPreference = "Stop"

$ScriptDir = $PSScriptRoot
$ProjectDir = Split-Path -Parent $ScriptDir
$LogPath = Join-Path $ScriptDir "windows-smoke.log"

Start-Transcript -Path $LogPath -Force | Out-Null

$ServerProcess = $null
$PassCount = 0
$GateBCrossCleanup = $null

function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw "ASSERT FAILED: $Message" }
    $script:PassCount++
    Write-Host "PASS: $Message"
}

function Invoke-Api {
    param([string]$Method, [string]$Path, $Body = $null)
    $uri = "http://127.0.0.1:$Port$Path"
    if ($null -ne $Body) {
        # PS 5.1 mangles non-ASCII string bodies (unicode entry keys never
        # arrive intact -> spurious 400s). Send explicit UTF-8 bytes.
        $json = $Body | ConvertTo-Json -Depth 6
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
        return Invoke-RestMethod -Uri $uri -Method $Method -ContentType "application/json" `
            -Body $bytes
    }
    return Invoke-RestMethod -Uri $uri -Method $Method
}

try {
    Write-Host "== Anime Tracker Windows smoke (Gate A) =="
    Write-Host "Project: $ProjectDir"
    Write-Host "Platform: $($PSVersionTable.PSVersion) / $env:OS"
    Assert-True ($env:OS -eq "Windows_NT") "running on Windows"

    # --- Hermetic sandbox under %TEMP% -----------------------------------
    $SmokeRoot  = Join-Path $env:TEMP "anime-tracker-smoke"
    $Staging    = Join-Path $env:TEMP "anime-tracker-smoke-src"
    $ConfigDir  = Join-Path $SmokeRoot "config"
    $DataDir    = Join-Path $SmokeRoot "data"
    $PlayerLog  = Join-Path $SmokeRoot "fake-player.log"
    $StubDir    = Join-Path $env:TEMP "anime tracker smoke\Player Bin"   # spaces on purpose
    $StubExe    = Join-Path $StubDir "fake-player.exe"

    foreach ($d in @($SmokeRoot, $Staging)) {
        if (Test-Path $d) { Remove-Item $d -Recurse -Force }
    }
    New-Item -ItemType Directory -Force -Path $ConfigDir, $DataDir, $StubDir | Out-Null

    # Redirect app state into the sandbox for every child process.
    $env:ANIME_TRACKER_CONFIG_DIR = $ConfigDir
    $env:ANIME_TRACKER_DATA_DIR   = $DataDir
    $env:FAKE_PLAYER_LOG          = $PlayerLog
    $env:ANIME_TRACKER_SMOKE_PORT = [string]$Port

    # --- Stage a clean copy of the project -------------------------------
    Write-Host "`n-- Staging project copy to $Staging"
    robocopy $ProjectDir $Staging /E /XD .venv .old __pycache__ .pytest_cache .git /XF windows-smoke.log | Out-Null
    if ($LASTEXITCODE -gt 7) { throw "robocopy failed with exit code $LASTEXITCODE" }
    Assert-True (Test-Path (Join-Path $Staging "pyproject.toml")) "project staged under %TEMP%"

    # --- Install step ------------------------------------------------------
    Write-Host "`n-- uv tool install --force $Staging"
    & uv tool install --force $Staging
    if ($LASTEXITCODE -ne 0) { throw "uv tool install failed ($LASTEXITCODE)" }
    $cmd = Get-Command anime-tracker -ErrorAction SilentlyContinue
    if (-not $cmd) {
        $uvBin = Join-Path $HOME ".local\bin"
        $env:PATH = "$env:PATH;$uvBin"
        $cmd = Get-Command anime-tracker -ErrorAction SilentlyContinue
    }
    Assert-True ($null -ne $cmd) "anime-tracker command installed and on PATH: $($cmd.Source)"

    # --- Default state dirs resolve under %APPDATA% ------------------------
    Write-Host "`n-- %APPDATA% state-dir assertion (overrides removed)"
    Remove-Item Env:ANIME_TRACKER_CONFIG_DIR -ErrorAction SilentlyContinue
    Remove-Item Env:ANIME_TRACKER_DATA_DIR -ErrorAction SilentlyContinue
    $dirOut = @(& uv run --project $Staging python -c "from anime_tracker import paths; print(paths.config_dir()); print(paths.data_dir())")
    if ($LASTEXITCODE -ne 0 -or $dirOut.Count -lt 2) { throw "paths probe failed ($LASTEXITCODE): $dirOut" }
    $appData = $env:APPDATA
    Assert-True ($appData -and ([string]$dirOut[0]).StartsWith($appData)) "config dir under %APPDATA%: $($dirOut[0])"
    Assert-True ($appData -and ([string]$dirOut[1]).StartsWith($appData)) "data dir under %APPDATA%: $($dirOut[1])"
    $env:ANIME_TRACKER_CONFIG_DIR = $ConfigDir
    $env:ANIME_TRACKER_DATA_DIR   = $DataDir

    # --- Temp library fixture ----------------------------------------------
    Write-Host "`n-- Building temp library under $SmokeRoot"
    $Completed = Join-Path $SmokeRoot "Completed"
    $Discs     = Join-Path $SmokeRoot "Discs"
    $ShowDir   = Join-Path $Completed "Show A"
    $DiscDir   = Join-Path $Discs "Movie Disc"
    New-Item -ItemType Directory -Force -Path $ShowDir | Out-Null
    "fake episode 1" | Set-Content (Join-Path $ShowDir "Show A - 01.mkv")
    "fake episode 2" | Set-Content (Join-Path $ShowDir "Show A - 02.mkv")
    $StreamDir = Join-Path $DiscDir "BDMV\STREAM"
    New-Item -ItemType Directory -Force -Path $StreamDir | Out-Null
    "" | Set-Content (Join-Path $DiscDir "BDMV\index.bdmv")
    "" | Set-Content (Join-Path $StreamDir "00000.m2ts")
    Assert-True (Test-Path (Join-Path $ShowDir "Show A - 01.mkv")) "temp library fixture created"

    # --- Stub player exe (path contains spaces; logs argv) -----------------
    Write-Host "`n-- Compiling stub player exe at $StubExe"
    $stubSrc = @"
using System;
using System.IO;
class Program {
    static void Main(string[] args) {
        string log = Environment.GetEnvironmentVariable("FAKE_PLAYER_LOG");
        if (string.IsNullOrEmpty(log)) log = Path.Combine(Path.GetTempPath(), "fake-player.log");
        using (var w = new StreamWriter(log, true)) {
            w.WriteLine("ARGV-BEGIN");
            foreach (var a in args) w.WriteLine("[" + a + "]");
            w.WriteLine("ARGV-END");
        }
    }
}
"@
    $stubCsPath = Join-Path $SmokeRoot "FakePlayer.cs"
    $stubSrc | Set-Content $stubCsPath -Encoding ASCII
    # Normalize to a plain path string: Get-Command results expose .Source,
    # Get-Item results expose .FullName — mixing shapes breaks invocation.
    $cscExe = $null
    $cscCmd = Get-Command csc.exe -ErrorAction SilentlyContinue
    if ($cscCmd) { $cscExe = $cscCmd.Source }
    if (-not $cscExe) {
        $cscPath = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
        if (Test-Path $cscPath) { $cscExe = $cscPath }
    }
    if ($cscExe) {
        & $cscExe /nologo "/out:$StubExe" "$stubCsPath"
        if ($LASTEXITCODE -ne 0) { throw "stub player compile failed (csc exit $LASTEXITCODE)" }
    } else {
        Add-Type -Path $stubCsPath -OutputAssembly $StubExe -OutputType ConsoleApplication
    }
    Assert-True (Test-Path $StubExe) "stub player exe compiled (spaces in path)"

    # --- Start the server ----------------------------------------------------
    Write-Host "`n-- Starting server on http://127.0.0.1:$Port"
    $Runner = Join-Path $SmokeRoot "run-server.py"
    @"
import os
from anime_tracker.app import create_app
port = int(os.environ.get("ANIME_TRACKER_SMOKE_PORT", "18765"))
create_app().run(host="127.0.0.1", port=port)
"@ | Set-Content $Runner -Encoding ASCII

    $ServerProcess = Start-Process -FilePath "uv" `
        -ArgumentList @("run", "--project", $Staging, "python", $Runner) `
        -RedirectStandardOutput (Join-Path $SmokeRoot "server.out.log") `
        -RedirectStandardError (Join-Path $SmokeRoot "server.err.log") `
        -WindowStyle Hidden -PassThru

    $health = $null
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        try {
            $health = Invoke-Api -Method GET -Path "/api/health"
            if ($health.ok) { break }
        } catch { Start-Sleep -Milliseconds 750 }
    }
    Assert-True ($null -ne $health -and $health.ok -eq $true) "health endpoint ok (version $($health.version))"

    # --- Picker drives (Windows) ---------------------------------------------
    $picker = Invoke-Api -Method GET -Path "/api/picker"
    Assert-True ($picker.drives.Count -ge 1) "picker lists drives on Windows: $($picker.drives -join ', ')"

    # --- Library empty, then after registering fixture roots -----------------
    $lib = Invoke-Api -Method GET -Path "/api/library"
    Assert-True ($lib.entries.Count -eq 0) "library empty before roots registered"

    Invoke-Api -Method POST -Path "/api/roots" -Body @{ path = $Completed; kind = "completed" } | Out-Null
    Invoke-Api -Method POST -Path "/api/roots" -Body @{ path = $Discs; kind = "completed" } | Out-Null

    $lib = Invoke-Api -Method GET -Path "/api/library"
    $showEntry = $lib.entries | Where-Object { $_.name -eq "Show A" } | Select-Object -First 1
    $discEntry = $lib.entries | Where-Object { $_.name -eq "Movie Disc" } | Select-Object -First 1
    Assert-True ($null -ne $showEntry -and $showEntry.available -eq 2) "Show A discovered with 2 items"
    Assert-True ($null -ne $discEntry -and $discEntry.available -eq 1) "BDMV disc entry discovered as 1 item"

    $detail = Invoke-Api -Method GET -Path "/api/show?key=$([uri]::EscapeDataString($showEntry.key))"
    Assert-True ($detail.items.Count -eq 2 -and $detail.items[0].episode -eq 1) "show detail lists ordered items"
    Assert-True (-not ([string]$detail.items[0].label).Contains($SmokeRoot)) "no absolute paths serialized in items"

    # --- Watched marker through the API ---------------------------------------
    Invoke-Api -Method POST -Path "/api/watched" -Body @{ key = $showEntry.key; count = 1 } | Out-Null
    Assert-True (Test-Path (Join-Path $ShowDir "1.txt")) "POST /api/watched wrote 1.txt in the entry folder"

    # --- Player launch via stub exe (spaces + unicode-safe argv) --------------#
    Invoke-Api -Method PUT -Path "/api/settings" -Body @{ player_preset = "custom"; player_custom_path = $StubExe } | Out-Null

    # Poll until the log actually contains the expected argv line. The stub
    # appends asynchronously (separate process), so merely finding the log
    # file does not mean the latest launch has been recorded yet.
    function Wait-PlayerLog([string]$Needle) {
        $end = (Get-Date).AddSeconds(20)
        $content = ""
        while ((Get-Date) -lt $end) {
            if (Test-Path $PlayerLog) {
                try { $content = Get-Content $PlayerLog -Raw -ErrorAction SilentlyContinue } catch { $content = "" }
                if ($content -and $content.Contains($Needle)) { return $content }
            }
            Start-Sleep -Milliseconds 400
        }
        return $content
    }

    $ep1 = Join-Path $ShowDir "Show A - 01.mkv"
    Invoke-Api -Method POST -Path "/api/play" -Body @{ key = $showEntry.key; item_index = 0 } | Out-Null
    $log1 = Wait-PlayerLog "[$ep1]"
    Assert-True ($log1.Contains("[$ep1]")) "stub player received episode file path as one argv element"

    Invoke-Api -Method POST -Path "/api/play" -Body @{ key = $discEntry.key; item_index = 0 } | Out-Null
    $log2 = Wait-PlayerLog "[$DiscDir]"
    Assert-True ($log2.Contains("[$DiscDir]")) "stub player received BDMV disc FOLDER as argv element"

    # --- State lives in the redirected dirs, not the library ------------------
    # history.jsonl exists because /api/watched ran above; meta.json would
    # only exist after a successful metadata sync, which needs the network,
    # so assert on the state files this run actually produces.
    Assert-True (Test-Path (Join-Path $DataDir "history.jsonl")) "history state written under redirected data dir"
    $settingsOnDisk = Get-Content (Join-Path $ConfigDir "settings.json") -Raw | ConvertFrom-Json
    Assert-True ($settingsOnDisk.roots.Count -eq 2) "settings persisted (2 roots) in redirected config dir"

    # =======================================================================
    # Gate B (Task 10)
    # =======================================================================
    Write-Host "`n== Gate B =="

    # --- Installed CLI answers --version ------------------------------------
    $versionOut = (& anime-tracker --version | Out-String).Trim()
    Assert-True ($LASTEXITCODE -eq 0 -and $versionOut.Length -gt 0) "anime-tracker --version answers: $versionOut"

    # --- Spaced + unicode episode through the spaced custom player -----------
    # Non-ASCII built from code points so this script stays pure ASCII
    # (PS 5.1 reads BOM-less scripts as ANSI).
    $CafeName = "Show B Caf" + [char]0x00E9
    $CafeDir = Join-Path $Completed $CafeName
    $CafeEpName = "Show B - " + [char]0x00E9 + "pisode 01.mkv"
    $CafeEp = Join-Path $CafeDir $CafeEpName
    New-Item -ItemType Directory -Force -Path $CafeDir | Out-Null
    "fake unicode episode" | Set-Content -Path $CafeEp

    $cafeEntry = $null
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline -and -not $cafeEntry) {
        Start-Sleep -Milliseconds 750
        $libNow = Invoke-Api -Method GET -Path "/api/library"
        $cafeEntry = $libNow.entries | Where-Object { $_.name -eq $CafeName } | Select-Object -First 1
    }
    Assert-True ($null -ne $cafeEntry) "unicode/space entry discovered: $CafeName"

    Invoke-Api -Method POST -Path "/api/play" -Body @{ key = $cafeEntry.key; item_index = 0 } | Out-Null
    $logUnicode = ""
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path $PlayerLog) {
            $logUnicode = [System.IO.File]::ReadAllText($PlayerLog, [System.Text.Encoding]::UTF8)
            if ($logUnicode.Contains("[$CafeEp]")) { break }
        }
        Start-Sleep -Milliseconds 400
    }
    Assert-True ($logUnicode.Contains("[$CafeEp]")) "stub player received spaced+unicode episode path as one argv element"

    # --- Explorer-reveal + spaced custom player argv (stub exes, Python probe) -
    # Copy the stub to explorer.exe in the (spaced) stub dir and put that dir
    # first on PATH for the probe child only, so playback's which("explorer.exe")
    # resolves to the stub. The probe builds both argvs, launches both stubs,
    # and asserts the logged argv elements; a failed assert exits non-zero.
    Write-Host "`n-- Gate B playback argv probe (explorer reveal + spaced custom player)"
    $ExplorerStub = Join-Path $StubDir "explorer.exe"
    Copy-Item $StubExe $ExplorerStub -Force
    $Probe = Join-Path $SmokeRoot "gateb-probe.py"
    @"
import os, sys, time
from pathlib import Path
from anime_tracker import playback
from anime_tracker.settings import Settings

stub = Path(os.environ["GATEB_STUB_EXE"])
explorer_stub = Path(os.environ["GATEB_EXPLORER_STUB"])
ep = Path(os.environ["GATEB_EPISODE"])
folder = ep.parent
log = Path(os.environ["FAKE_PLAYER_LOG"])
before = log.read_text(encoding="utf-8", errors="ignore") if log.exists() else ""

def wait_for(needle):
    deadline = time.time() + 20
    while time.time() < deadline:
        text = log.read_text(encoding="utf-8", errors="ignore") if log.exists() else ""
        if needle in text[len(before):]:
            return True
        time.sleep(0.4)
    return False

# Spaced custom player path (prefix is the stub itself; target stays one element).
player_settings = Settings(player_preset="custom", player_custom_path=str(stub))
pargv = playback.build_player_argv(player_settings, ep)
assert pargv == [str(stub), str(ep)], pargv
playback.launch_player(player_settings, ep)
assert wait_for("[" + str(ep) + "]"), "player stub never logged episode argv"
print("PASS: probe spaced custom player argv is [stub exe, episode]")

# Explorer reveal: /select, and the file are separate argv elements.
fm_settings = Settings(file_manager_preset="explorer")
fargv = playback.build_file_manager_argv(fm_settings, folder, reveal=ep)
assert fargv[1:] == ["/select,", str(ep)], fargv
resolved = Path(fargv[0]).resolve()
assert str(resolved).lower() == str(explorer_stub.resolve()).lower(), fargv
playback.launch_file_manager(fm_settings, folder, reveal=ep)
assert wait_for("[/select,]"), "explorer stub never logged /select, argv"
assert wait_for("[" + str(ep) + "]"), "explorer stub never logged reveal target argv"
print("PASS: probe explorer reveal argv is [stub explorer.exe, /select,, episode]")
"@ | Set-Content $Probe -Encoding ASCII

    $env:GATEB_STUB_EXE = $StubExe
    $env:GATEB_EXPLORER_STUB = $ExplorerStub
    $env:GATEB_EPISODE = $ep1
    $savedPath = $env:PATH
    try {
        $env:PATH = "$StubDir;$env:PATH"
        # No 2>&1 here: under $ErrorActionPreference=Stop (PS 5.1) redirecting
        # a native command's stderr can surface benign uv warnings as
        # terminating errors. Probe tracebacks still reach the transcript.
        $probeOut = @(& uv run --project $Staging python $Probe)
        $probeExit = $LASTEXITCODE
    } finally {
        $env:PATH = $savedPath
        Remove-Item Env:GATEB_STUB_EXE -ErrorAction SilentlyContinue
        Remove-Item Env:GATEB_EXPLORER_STUB -ErrorAction SilentlyContinue
        Remove-Item Env:GATEB_EPISODE -ErrorAction SilentlyContinue
    }
    $probeOut | ForEach-Object { Write-Host $_ }
    Assert-True ($probeExit -eq 0) "Gate B playback argv probe exited 0 (explorer reveal + spaced custom player)"

    # --- Cross-volume move between two temp drives (skip-with-note if none) ----
    Write-Host "`n-- Gate B cross-volume move"
    $tempQualifier = [System.IO.Path]::GetPathRoot($SmokeRoot)
    $otherDrive = [System.IO.DriveInfo]::GetDrives() |
        Where-Object { $_.IsReady -and ($_.DriveType.ToString() -in @("Fixed", "Removable")) -and $_.Name -ne $tempQualifier } |
        Select-Object -First 1
    if (-not $otherDrive) {
        Write-Warning "SKIP: no second ready drive for cross-volume move (temp on $tempQualifier); move logic is covered on Linux by tests/test_moves.py"
    } else {
        $GateBCrossCleanup = Join-Path $otherDrive.Name "anime-tracker-smoke-gateb"
        $CrossRoot = Join-Path $GateBCrossCleanup "Ongoing"
        New-Item -ItemType Directory -Force -Path $CrossRoot | Out-Null
        Invoke-Api -Method POST -Path "/api/roots" -Body @{ path = $CrossRoot; kind = "ongoing" } | Out-Null

        $moveResp = Invoke-Api -Method POST -Path "/api/move" -Body @{ key = $showEntry.key; dest_root = $CrossRoot }
        Assert-True ($moveResp.ok -eq $true) "cross-volume move API ok ($($otherDrive.Name.TrimEnd('\')))"
        Assert-True (Test-Path (Join-Path $CrossRoot "Show A\Show A - 01.mkv")) "cross-volume destination has episode files"
        Assert-True (Test-Path (Join-Path $CrossRoot "Show A\1.txt")) "cross-volume destination kept 1.txt progress"
        Assert-True (-not (Test-Path $ShowDir)) "cross-volume source entry folder removed after move"
    }

    # --- Reinstall keeps app-data state ----------------------------------------
    # Seed a settings file under a sandbox %APPDATA% (no env overrides, so
    # paths.py resolves via %APPDATA%), hash it, reinstall with --force, then
    # assert the hash is unchanged and the file still loads marker values.
    # `uv tool upgrade` has no --force and resolves from an index, so the
    # local-staging reinstall is `uv tool install --force $Staging`.
    Write-Host "`n-- Gate B reinstall preserves %APPDATA% state (sandbox %APPDATA%)"
    $GateBAppData = Join-Path $SmokeRoot "AppDataGateB"
    New-Item -ItemType Directory -Force -Path $GateBAppData | Out-Null
    $savedAppData = $env:APPDATA
    try {
        Remove-Item Env:ANIME_TRACKER_CONFIG_DIR -ErrorAction SilentlyContinue
        Remove-Item Env:ANIME_TRACKER_DATA_DIR -ErrorAction SilentlyContinue
        $env:APPDATA = $GateBAppData
        $seedOut = @(& uv run --project $Staging python -c "from anime_tracker import paths, settings; paths.ensure_app_dirs(); p = paths.config_dir() / 'settings.json'; settings.save_settings(p, settings.Settings(open_browser=False)); print(p)")
        if ($LASTEXITCODE -ne 0) { throw "Gate B settings seed failed: $seedOut" }
        $gateBSettings = Join-Path $GateBAppData "personal-anime-tracker\settings.json"
        Assert-True (Test-Path $gateBSettings) "sandbox %APPDATA% settings seeded: $gateBSettings"
        $hashBefore = (Get-FileHash $gateBSettings -Algorithm SHA256).Hash

        & uv tool install --force $Staging
        if ($LASTEXITCODE -ne 0) { throw "Gate B reinstall (uv tool install --force) failed ($LASTEXITCODE)" }

        Assert-True (Test-Path $gateBSettings) "settings file still present after reinstall"
        $hashAfter = (Get-FileHash $gateBSettings -Algorithm SHA256).Hash
        Assert-True ($hashBefore -eq $hashAfter) "settings hash unchanged across reinstall ($hashBefore)"

        $reloadOut = @(& uv run --project $Staging python -c "from anime_tracker import paths, settings; s = settings.load_settings(paths.config_dir() / 'settings.json'); print(s.open_browser)")
        Assert-True ($LASTEXITCODE -eq 0 -and ($reloadOut -join "") -match "False") "settings still load after reinstall (open_browser=False): $($reloadOut -join ' ')"
    } finally {
        if ($null -ne $savedAppData) { $env:APPDATA = $savedAppData }
        $env:ANIME_TRACKER_CONFIG_DIR = $ConfigDir
        $env:ANIME_TRACKER_DATA_DIR = $DataDir
    }

    # --- Recycle Bin (real Win32 calls, files from the sandbox only) ------------
    # An unrelated file is recycled by .NET first, to prove that purging ours
    # leaves other Recycle Bin items alone. Names carry a per-run stamp because
    # the Recycle Bin keeps items from earlier runs.
    Write-Host "`n-- Recycle Bin"
    $RecycleDir = Join-Path $SmokeRoot "recycle"
    New-Item -ItemType Directory -Force -Path $RecycleDir | Out-Null
    $stamp = (Get-Date).Ticks
    $UnrelatedFile = Join-Path $RecycleDir "smoke unrelated $stamp.mkv"
    $TrashFile = Join-Path $RecycleDir ("smoke " + [char]0x00E9 + "pisode $stamp.mkv")
    $RestoreName = "smoke restore me $stamp.mkv"
    $RestoreFile = Join-Path $RecycleDir $RestoreName
    foreach ($f in @($UnrelatedFile, $TrashFile, $RestoreFile)) {
        "fake episode" | Set-Content -LiteralPath $f
    }
    Add-Type -AssemblyName Microsoft.VisualBasic
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($UnrelatedFile, "OnlyErrorDialogs", "SendToRecycleBin")
    Assert-True (-not (Test-Path -LiteralPath $UnrelatedFile)) "unrelated file recycled by .NET"

    $RecycleProbe = Join-Path $SmokeRoot "recycle-probe.py"
    @"
import os
from pathlib import Path
from anime_tracker.trash import default_trash, parse_recycle_info

def check(ok, what):
    if not ok:
        raise SystemExit("FAIL: probe " + what)
    print("PASS: probe " + what)

def has_record(path):
    wanted = str(path.parent.resolve() / path.name).lower()
    bin_root = Path(path.anchor) / "`$Recycle.Bin"
    for folder in bin_root.iterdir():
        try:
            records = [p for p in folder.iterdir() if p.name.upper().startswith("`$I")]
        except OSError:
            continue
        for record in records:
            info = parse_recycle_info(record.read_bytes())
            if info and info[0].lower() == wanted:
                return True
    return False

unrelated = Path(os.environ["SMOKE_UNRELATED"])
target = Path(os.environ["SMOKE_TRASH"])
restore = Path(os.environ["SMOKE_RESTORE"])
trash = default_trash()
check(type(trash).__name__ == "WindowsTrash", "default_trash is the Recycle Bin")
check(has_record(unrelated), "unrelated file has a Recycle Bin record")

copy = trash.move(target)
check(not target.exists(), "move removed the original")
check(trash.status(copy) == "present", "status is present")
check(trash.purge(copy) is True, "purge returned True")
check(trash.status(copy) == "gone", "status is gone after purge")
check(has_record(unrelated), "unrelated record survived the purge")

left = trash.move(restore)
check(trash.status(left) == "present", "file left for the manual restore is present")
"@ | Set-Content $RecycleProbe -Encoding ASCII

    $env:SMOKE_UNRELATED = $UnrelatedFile
    $env:SMOKE_TRASH = $TrashFile
    $env:SMOKE_RESTORE = $RestoreFile
    try {
        $recycleOut = @(& uv run --project $Staging python $RecycleProbe)
        $recycleExit = $LASTEXITCODE
    } finally {
        Remove-Item Env:SMOKE_UNRELATED -ErrorAction SilentlyContinue
        Remove-Item Env:SMOKE_TRASH -ErrorAction SilentlyContinue
        Remove-Item Env:SMOKE_RESTORE -ErrorAction SilentlyContinue
    }
    $recycleOut | ForEach-Object { Write-Host $_ }
    Assert-True ($recycleExit -eq 0) "Recycle Bin probe exited 0"
    Write-Host "MANUAL: restore `"$RestoreName`" from the Recycle Bin and confirm it returns to $RecycleDir"

    # --- Optional live AniList check (warn-only, network-dependent) ------------
    if (-not $SkipAniList) {
        Write-Host "`n-- Optional live AniList check (warn-only)"
        try {
            $resp = & curl.exe -s -m 15 -X POST "https://graphql.anilist.co" `
                -H "Content-Type: application/json" `
                --data-raw '{"query":"query { Media(id: 1, type: ANIME) { id } }"}'
            if ($resp -like '*"id":1*') {
                Write-Host "PASS: live AniList single-search responded"
                $script:PassCount++
            } else {
                Write-Warning "AniList check inconclusive (unexpected response): $resp"
            }
        } catch {
            Write-Warning "AniList check skipped/failed (offline?): $($_.Exception.Message)"
        }
    }

    Write-Host "`n== Gate A + Gate B smoke PASSED ($PassCount assertions) =="
    Write-Host "Sandbox kept for inspection: $SmokeRoot"
    Write-Host "Server log: $(Join-Path $SmokeRoot 'server.err.log')"
}
catch {
    Write-Host "`n== Gate A + Gate B smoke FAILED: $($_.Exception.Message) =="
    throw
}
finally {
    if ($ServerProcess -and -not $ServerProcess.HasExited) {
        Stop-Process -Id $ServerProcess.Id -Force -ErrorAction SilentlyContinue
    }
    if ($GateBCrossCleanup -and (Test-Path $GateBCrossCleanup)) {
        Remove-Item $GateBCrossCleanup -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item Env:ANIME_TRACKER_CONFIG_DIR -ErrorAction SilentlyContinue
    Remove-Item Env:ANIME_TRACKER_DATA_DIR -ErrorAction SilentlyContinue
    Stop-Transcript | Out-Null
}
