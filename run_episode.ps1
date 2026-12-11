<#
.SYNOPSIS
    Orkestrator PowerShell untuk Automated Documentary Video Pipeline (Zero-Subscription).
.EXAMPLE
    .\run_episode.ps1 -EpisodeDir episodes/ep01_produksi
    .\run_episode.ps1 -EpisodeDir episodes/ep01_produksi -StartFrom 02 -Force
    .\run_episode.ps1 -EpisodeDir episodes/ep01_produksi -CleanWork
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$EpisodeDir,

    [ValidateSet("00a", "00b", "00c", "01a", "01b", "02", "03", "04")]
    [string]$StartFrom = "00a",

    [switch]$Force,

    [switch]$CleanWork
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment tidak ditemukan di: $PythonExe. Jalankan setup Fase 0 terlebih dahulu."
    exit 1
}

if (-not (Test-Path $EpisodeDir)) {
    Write-Error "Folder episode tidak ditemukan: $EpisodeDir"
    exit 1
}

$EpisodePath = (Resolve-Path $EpisodeDir).Path
$BriefPath = Join-Path $EpisodePath "brief.json"
if (-not (Test-Path $BriefPath)) {
    Write-Error "File brief.json tidak ditemukan di: $EpisodePath"
    exit 1
}

$LogPath = Join-Path $EpisodePath "pipeline.log"

function Write-Log {
    param([string]$Message)
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "[$ts] $Message"
    Write-Host $line
    Add-Content -Path $LogPath -Value $line -Encoding UTF8
}

$Stages = @(
    @{ Id = "00a"; Script = "scripts\00a_generate_script.py"; Desc = "Generate Outline & Narration" },
    @{ Id = "00b"; Script = "scripts\00b_generate_vo.py";     Desc = "Generate Voice-Over (edge-tts + loudnorm)" },
    @{ Id = "00c"; Script = "scripts\00c_generate_srt.py";    Desc = "Generate Subtitles (faster-whisper)" },
    @{ Id = "01a"; Script = "scripts\01a_fetch_assets.py";    Desc = "Fetch Public Domain Assets" },
    @{ Id = "01b"; Script = "scripts\01b_filter_assets.py";   Desc = "Filter & Normalize Assets" },
    @{ Id = "02";  Script = "scripts\02_visual_matcher.py";   Desc = "Semantic Visual Matching (OpenCLIP)" },
    @{ Id = "03";  Script = "scripts\03_compose_beats.py";    Desc = "Compose 1080p Beat Clips" },
    @{ Id = "04";  Script = "scripts\04_assemble_video.py";   Desc = "Assemble Final Video & Credits" }
)

$StartIdx = -1
for ($i = 0; $i -lt $Stages.Count; $i++) {
    if ($Stages[$i].Id -eq $StartFrom) {
        $StartIdx = $i
        break
    }
}

$PipelineStart = Get-Date
Write-Log "============================================================"
Write-Log "START PIPELINE | Episode: $EpisodePath | StartFrom: $StartFrom | Force: $($Force.IsPresent) | CleanWork: $($CleanWork.IsPresent)"

for ($i = $StartIdx; $i -lt $Stages.Count; $i++) {
    $st = $Stages[$i]
    $ScriptPath = Join-Path $ProjectRoot $st.Script
    $StageStart = Get-Date
    Write-Log "--> [$($st.Id)] Mulai: $($st.Desc)"

    $PyArgs = @($ScriptPath, "--episode", $EpisodePath)
    if ($Force.IsPresent) {
        $PyArgs += "--force"
    }

    & $PythonExe @PyArgs
    $ExitCode = $LASTEXITCODE
    $StageDur = ((Get-Date) - $StageStart).TotalSeconds

    if ($ExitCode -ne 0) {
        Write-Log "ERROR: Tahap [$($st.Id)] gagal dengan exit code $ExitCode setelah $([math]::Round($StageDur, 2))s. Eksekusi dihentikan (output sebelumnya tetap aman)."
        exit $ExitCode
    }

    Write-Log "<-- [$($st.Id)] Selesai dalam $([math]::Round($StageDur, 2))s"
}

if ($CleanWork.IsPresent) {
    $FinalVideo = Join-Path $EpisodePath "final_output.mp4"
    $WorkDir = Join-Path $EpisodePath "work"
    $IsFinalOk = $false

    if ((Test-Path $FinalVideo) -and ((Get-Item $FinalVideo).Length -gt 100000)) {
        & ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 $FinalVideo | Out-Null
        if ($LASTEXITCODE -eq 0) {
            $IsFinalOk = $true
        }
    }

    if ($IsFinalOk -and (Test-Path $WorkDir)) {
        $ToDelete = @()
        $ToDelete += Get-ChildItem -Path $WorkDir -Filter "beat_*.mp4" -ErrorAction SilentlyContinue
        $VideoOnly = Join-Path $WorkDir "video_only.mp4"
        if (Test-Path $VideoOnly) {
            $ToDelete += Get-Item $VideoOnly
        }
        $FreedBytes = ($ToDelete | Measure-Object -Property Length -Sum).Sum
        foreach ($f in $ToDelete) {
            Remove-Item -Path $f.FullName -Force
        }
        $FreedMB = if ($FreedBytes) { [math]::Round($FreedBytes / 1MB, 2) } else { 0 }
        Write-Log "CleanWork: Menghapus $($ToDelete.Count) file sementara ($FreedMB MB dibebaskan)."
    } else {
        Write-Log "CleanWork dilewati: final_output.mp4 belum terverifikasi valid."
    }
}

$TotalDur = ((Get-Date) - $PipelineStart).TotalSeconds
Write-Log "PIPELINE SELESAI | Total Durasi: $([math]::Round($TotalDur, 2))s"
Write-Log "============================================================"
exit 0
