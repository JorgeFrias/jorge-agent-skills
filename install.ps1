# Windows equivalent of install.sh. Run from PowerShell:  .\install.ps1
# Symlinks need Developer Mode or an elevated shell; without them folders become junctions
# (still live) and agent files become copies (re-run after git pull).
$ErrorActionPreference = 'Stop'

$SkillsDir = Join-Path $PSScriptRoot 'skills'
$AgentsDir = Join-Path $PSScriptRoot 'agents'
if (-not (Test-Path $SkillsDir -PathType Container)) {
    Write-Error "skills directory not found at $SkillsDir"
}

$ConfigDir = Join-Path $HOME '.gemini\config'
$SkillsJson = Join-Path $ConfigDir 'skills.json'
$ClaudeSkillsDir = Join-Path $HOME '.claude\skills'
$ClaudeAgentsDir = Join-Path $HOME '.claude\agents'
$CopiesManifest = Join-Path $ClaudeAgentsDir '.agent-skills-copies'  # agent files this script copied, safe to overwrite

function Get-Link($Path) {
    # Works for dangling links too, which Test-Path reports as missing.
    $parent = Split-Path $Path -Parent
    if (-not (Test-Path $parent)) { return $null }
    Get-ChildItem -LiteralPath $parent -Force | Where-Object { $_.Name -eq (Split-Path $Path -Leaf) } | Select-Object -First 1
}

function Test-IsLink($Item) { $Item -and $Item.LinkType -in @('SymbolicLink', 'Junction') }

function Get-LinkTarget($Item) { @($Item.Target)[0] }

function Remove-Link($Item) {
    # Delete only the link, never what it points to (Remove-Item can recurse into a junction's target).
    if ($Item.PSIsContainer) { [System.IO.Directory]::Delete($Item.FullName, $false) }
    else { [System.IO.File]::Delete($Item.FullName) }
}

function New-DirLink($Dest, $Source) {
    $existing = Get-Link $Dest
    if ($existing -and -not (Test-IsLink $existing)) {
        Write-Warning "skipped ${Dest}: a real folder shadows this repo's skills. Move it away and re-run."
        return
    }
    if ($existing) { Remove-Link $existing }
    try { New-Item -ItemType SymbolicLink -Path $Dest -Target $Source | Out-Null }
    catch { New-Item -ItemType Junction -Path $Dest -Target $Source | Out-Null }
}

function New-FileLink($Dest, $Source, [ref]$Copied) {
    $existing = Get-Link $Dest
    $name = Split-Path $Dest -Leaf
    if ($existing -and -not (Test-IsLink $existing) -and $name -notin $Copied.Value) {
        Write-Warning "skipped ${Dest}: a real file shadows this repo's agent. Move it away and re-run."
        return
    }
    if ($existing) { Remove-Link $existing }
    try {
        New-Item -ItemType SymbolicLink -Path $Dest -Target $Source | Out-Null
        $Copied.Value = @($Copied.Value | Where-Object { $_ -ne $name })
    }
    catch {
        Copy-Item -LiteralPath $Source -Destination $Dest
        $Copied.Value = @($Copied.Value | Where-Object { $_ -ne $name }) + $name
        Write-Warning "copied $name (no symlink rights; enable Developer Mode for live links). Re-run after git pull."
    }
}

function Remove-DanglingLinks($Dir, $RepoDir) {
    Get-ChildItem -LiteralPath $Dir -Force | Where-Object {
        (Test-IsLink $_) -and -not (Test-Path -LiteralPath $_.FullName) -and
        "$(Get-LinkTarget $_)".StartsWith("$RepoDir$([IO.Path]::DirectorySeparatorChar)")
    } | ForEach-Object { Remove-Link $_ }
}

New-Item -ItemType Directory -Force -Path $ConfigDir, (Join-Path $HOME '.agents'), $ClaudeSkillsDir | Out-Null

# 1. Antigravity & open-standard global discovery links
Write-Host 'Configuring Antigravity & global discovery directories...'
New-DirLink (Join-Path $ConfigDir 'skills') $SkillsDir
New-DirLink (Join-Path $HOME '.agents\skills') $SkillsDir
$antigravity = Join-Path $HOME '.gemini\antigravity'
if (Test-Path $antigravity -PathType Container) { New-DirLink (Join-Path $antigravity 'skills') $SkillsDir }

# 2. Claude Code personal skills: one link per skill, so ~/.claude/skills stays a real folder
Write-Host 'Configuring Claude Code global skills directory...'
Remove-DanglingLinks $ClaudeSkillsDir $SkillsDir
Get-ChildItem -LiteralPath $SkillsDir -Directory | ForEach-Object {
    New-DirLink (Join-Path $ClaudeSkillsDir $_.Name) $_.FullName
}

# 2b. Claude Code subagents
if (Test-Path $AgentsDir -PathType Container) {
    Write-Host 'Configuring Claude Code subagents...'
    New-Item -ItemType Directory -Force -Path $ClaudeAgentsDir | Out-Null
    Remove-DanglingLinks $ClaudeAgentsDir $AgentsDir
    $copied = @(if (Test-Path $CopiesManifest) { Get-Content $CopiesManifest | Where-Object { $_ } })
    Get-ChildItem -LiteralPath $AgentsDir -Filter '*.md' -File | ForEach-Object {
        New-FileLink (Join-Path $ClaudeAgentsDir $_.Name) $_.FullName ([ref]$copied)
    }
    if ($copied.Count) { Set-Content -LiteralPath $CopiesManifest -Value $copied }
    elseif (Test-Path $CopiesManifest) { Remove-Item -LiteralPath $CopiesManifest }
}

# 3. Register the portable path in Antigravity's ~/.gemini/config/skills.json
$portable = if ($SkillsDir.StartsWith($HOME, [StringComparison]::OrdinalIgnoreCase)) {
    '~' + $SkillsDir.Substring($HOME.Length).Replace('\', '/')
} else { $SkillsDir }
Write-Host "Registering skills path in JSON config: $portable"

$data = $null
if ((Test-Path $SkillsJson) -and (Get-Item $SkillsJson).Length -gt 0) {
    try { $data = Get-Content -Raw -LiteralPath $SkillsJson | ConvertFrom-Json }
    catch { Write-Warning "Could not parse existing skills.json ($_). Creating new config." }
}
if (-not $data) { $data = [pscustomobject]@{ entries = @() } }
if ($data.entries -isnot [array]) { $data | Add-Member -NotePropertyName entries -NotePropertyValue @() -Force }
if (@($data.entries | Where-Object { $_.path -eq $portable }).Count -eq 0) {
    $data.entries = @($data.entries) + [pscustomobject]@{ path = $portable }
    # UTF-8 without BOM: a BOM breaks other readers of this file
    [System.IO.File]::WriteAllText($SkillsJson, ($data | ConvertTo-Json -Depth 10) + "`n", (New-Object System.Text.UTF8Encoding $false))
    Write-Host "Added entry for $portable to $SkillsJson"
} else {
    Write-Host "Entry $portable is already present in $SkillsJson"
}

Write-Host 'Global skills configured for Antigravity and Claude Code.'
Write-Host "Antigravity skills folder: $ConfigDir\skills -> $SkillsDir"
Write-Host "Antigravity JSON config:   $SkillsJson"
Write-Host "Claude Code skills folder: $ClaudeSkillsDir"
Write-Host "Claude Code agents folder: $ClaudeAgentsDir"
