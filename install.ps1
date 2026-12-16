# Windows equivalent of install.sh. Run from PowerShell:  .\install.ps1
# Claude Code gets the repo as the `jorge` plugin. Other agents get links; symlinks need Developer
# Mode or an elevated shell, and without them folders become junctions (still live).
$ErrorActionPreference = 'Stop'

$SkillsDir = Join-Path $PSScriptRoot 'skills'
$AgentsDir = Join-Path $PSScriptRoot 'agents'
if (-not (Test-Path $SkillsDir -PathType Container)) {
    Write-Error "skills directory not found at $SkillsDir"
}

$ConfigDir = Join-Path $HOME '.gemini\config'
$SkillsJson = Join-Path $ConfigDir 'skills.json'
$AgentsSkillsDir = Join-Path $HOME '.agents\skills'
$ClaudeAgentsDir = Join-Path $HOME '.claude\agents'
$CopiesManifest = Join-Path $ClaudeAgentsDir '.agent-skills-copies'  # agent files an older version copied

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

function Remove-RepoLinks($Dir) {
    # Links an older install made into this repo; links to anything else are left alone.
    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) { return }
    Get-ChildItem -LiteralPath $Dir -Force | Where-Object {
        (Test-IsLink $_) -and "$(Get-LinkTarget $_)".StartsWith("$PSScriptRoot$([IO.Path]::DirectorySeparatorChar)", [StringComparison]::OrdinalIgnoreCase)
    } | ForEach-Object { Remove-Link $_ }
}

New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null

# 1. Antigravity: links to the whole skills folder
Write-Host 'Configuring Antigravity & global discovery directories...'
New-DirLink (Join-Path $ConfigDir 'skills') $SkillsDir
$antigravity = Join-Path $HOME '.gemini\antigravity'
if (Test-Path $antigravity -PathType Container) { New-DirLink (Join-Path $antigravity 'skills') $SkillsDir }

# ~/.agents/skills is a real folder with one link per skill: tools like `npx skills` install
# into it, and a link to the whole folder would put their skills inside this repo.
$agentsLink = Get-Link $AgentsSkillsDir
if (Test-IsLink $agentsLink) { Remove-Link $agentsLink }
New-Item -ItemType Directory -Force -Path $AgentsSkillsDir | Out-Null
Remove-RepoLinks $AgentsSkillsDir
Get-ChildItem -LiteralPath $SkillsDir -Directory | ForEach-Object {
    New-DirLink (Join-Path $AgentsSkillsDir $_.Name) $_.FullName
}

# 2. Claude Code: install this repo as the `jorge` plugin (skills become /jorge:<name>)
# Remove what an older install.ps1 put in ~/.claude, or every skill would show up twice.
Remove-RepoLinks (Join-Path $HOME '.claude\skills')
Remove-RepoLinks $ClaudeAgentsDir
if (Test-Path -LiteralPath $CopiesManifest) {
    Get-Content -LiteralPath $CopiesManifest | Where-Object { $_ } | ForEach-Object {
        $copy = Join-Path $ClaudeAgentsDir $_
        if (Test-Path -LiteralPath $copy) { Remove-Item -LiteralPath $copy }
    }
    Remove-Item -LiteralPath $CopiesManifest
}
if (Get-Command claude -ErrorAction SilentlyContinue) {
    Write-Host 'Installing the jorge plugin for Claude Code...'
    if ((claude plugin list 2>$null) -match 'jorge@jorge-agent-skills') {
        claude plugin update jorge@jorge-agent-skills
    } else {
        claude plugin install jorge --marketplace $PSScriptRoot
    }
} else {
    Write-Warning 'claude CLI not found; skipped the Claude Code plugin. Install Claude Code and re-run.'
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
Write-Host "Agent skills folder:       $AgentsSkillsDir"
Write-Host 'Claude Code plugin:        jorge@jorge-agent-skills (skills are /jorge:<name>)'
