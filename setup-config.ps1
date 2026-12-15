param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot "config.json"),
    [string]$RobloxVersionsPath = (Join-Path $env:LOCALAPPDATA "Roblox\Versions")
)

$ErrorActionPreference = "Stop"

function Resolve-Launcher {
    param([string]$Name, [switch]$PythonOnly)
    # 1. Prefer .exe (works without Python, original behavior) - except for
    # PythonOnly targets: a stale os_mcp.exe from an old release would not
    # enforce the current OS policy/approval gate, so OS control only ever
    # runs the .py next to this script.
    if (-not $PythonOnly) {
        $exe = Join-Path $PSScriptRoot "$Name.exe"
        if (Test-Path -LiteralPath $exe -PathType Leaf) {
            return [pscustomobject]@{ Command = $exe; Args = @() }
        }
    }
    # 2. Fall back to .py via Python (security-patched versions)
    $script = Join-Path $PSScriptRoot "$Name.py"
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { return $null }
    # Find Python: py launcher, then python (excluding Windows Store stub)
    $py = Get-Command py -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py) { return [pscustomobject]@{ Command = $py.Source; Args = @("-3", $script) } }
    $python = Get-Command python.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*\WindowsApps\*" } | Select-Object -First 1
    if ($python) { return [pscustomobject]@{ Command = $python.Source; Args = @($script) } }
    $python3 = Get-Command python3.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*\WindowsApps\*" } | Select-Object -First 1
    if ($python3) { return [pscustomobject]@{ Command = $python3.Source; Args = @($script) } }
    return $null
}

function Test-OwnedEntry {
    param($Server, [string]$Name)
    if (-not $Server) { return $true }
    $command = [string]$Server.command
    if ([string]::IsNullOrWhiteSpace($command)) { return $true }
    if ([System.IO.Path]::GetFileName($command) -ieq "$Name.exe") { return $true }
    return ((@($Server.args) -join " ") -like "*$Name.py*")
}

if (Test-Path -LiteralPath $ConfigPath) {
    try {
        $configuration = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
    }
    catch {
        throw "Could not read '$ConfigPath' as JSON. Fix or delete it, then run start.bat again. $($_.Exception.Message)"
    }
    if (-not $configuration -or $configuration -isnot [System.Management.Automation.PSCustomObject]) {
        throw "'$ConfigPath' must contain a JSON object."
    }
    if (-not $configuration.PSObject.Properties["mcpServers"]) {
        $configuration | Add-Member -MemberType NoteProperty -Name mcpServers -Value ([pscustomobject]@{})
    }
}
else {
    $configuration = [pscustomobject]@{ mcpServers = [pscustomobject]@{} }
}

$targets = @(
    @{ Id = "vscode"; Name = "vscode_mcp"; Required = $true },
    @{ Id = "memory"; Name = "memory_mcp"; Required = $false },
    # OS control (v4.4.0): optional but on by default when os_mcp.py + Python
    # are present. PythonOnly so a stale os_mcp.exe can never bypass the
    # policy/approval gate in bridge.py + os_policy.py.
    @{ Id = "os"; Name = "os_mcp"; Required = $false; PythonOnly = $true }
)

foreach ($target in $targets) {
    $launcher = Resolve-Launcher -Name $target.Name -PythonOnly:([bool]$target.PythonOnly)
    $existing = $configuration.mcpServers.PSObject.Properties[$target.Id]

    if (-not $launcher) {
        if ($target.Required) {
            throw "$($target.Name).exe or $($target.Name).py was not found next to this script, and no Python 3 was detected. Install Python 3.8+ or re-download the release with .exe files."
        }
        Write-Host "$($target.Id) MCP skipped ($($target.Name) not found)."
        continue
    }

    if ($existing -and -not (Test-OwnedEntry -Server $existing.Value -Name $target.Name)) {
        Write-Host "Keeping your custom '$($target.Id)' MCP entry."
        continue
    }

    $entry = [pscustomobject]@{
        command = $launcher.Command
        args    = @($launcher.Args)
        env     = [pscustomobject]@{}
    }
    if ($existing) {
        $configuration.mcpServers.($target.Id) = $entry
    }
    else {
        Add-Member -InputObject $configuration.mcpServers -MemberType NoteProperty -Name $target.Id -Value $entry
    }
    Write-Host "$($target.Id) MCP configured: $($launcher.Command) $($launcher.Args -join ' ')"
}


# --- Roblox Studio MCP (optional target, reactivated 2026-12-15) -------------
# Studio installs its MCP executable under a version-* folder that changes on
# every Studio update, so re-detect it on every start.bat run. The entry is
# only written when StudioMCP.exe is found; a custom user entry (command
# basename other than StudioMCP.exe) is never overwritten, and a stale
# StudioMCP.exe entry is removed when Studio is no longer installed.
# Roblox is optional: never throw here, VS Code must keep working.
try {
    $studioMcp = Get-ChildItem -Path (Join-Path $RobloxVersionsPath "version-*\StudioMCP.exe") -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    # Fallback: some Studio installs only ship %LOCALAPPDATA%\Roblox\mcp.bat.
    # The bridge spawns servers without a shell, so a .bat must go through
    # cmd.exe /c; StudioMCP.exe --stdio above is always preferred.
    $studioMcpBat = Join-Path $env:LOCALAPPDATA "Roblox\mcp.bat"
    if (-not $studioMcp -and (Test-Path -LiteralPath $studioMcpBat -PathType Leaf)) {
        $studioMcp = Get-Item -LiteralPath $studioMcpBat
    }
    $existingRoblox = $configuration.mcpServers.PSObject.Properties["roblox"]
    $existingIsOurs = (-not $existingRoblox) -or (-not $existingRoblox.Value.command) -or `
        ([System.IO.Path]::GetFileName([string]$existingRoblox.Value.command) -ieq "StudioMCP.exe") -or `
        ((@($existingRoblox.Value.args) -join " ") -like "*Roblox\mcp.bat*")
    if ($studioMcp -and $existingIsOurs) {
        if ($studioMcp.Extension -ieq ".bat") {
            $robloxEntry = [pscustomobject]@{
                command = "cmd.exe"
                args    = @("/c", $studioMcp.FullName)
                env     = [pscustomobject]@{}
            }
        }
        else {
            $robloxEntry = [pscustomobject]@{
                command = $studioMcp.FullName
                args    = @("--stdio")
                env     = [pscustomobject]@{}
            }
        }
        if ($existingRoblox) {
            $configuration.mcpServers.roblox = $robloxEntry
        }
        else {
            Add-Member -InputObject $configuration.mcpServers -NotePropertyName "roblox" -NotePropertyValue $robloxEntry
        }
        Write-Host "roblox MCP configured: $($robloxEntry.command) $($robloxEntry.args -join ' ')"
        Write-Host "In Roblox Studio: Assistant > Manage MCP Servers > Enable Studio as MCP server, then open a place."
    }
    elseif ($studioMcp) {
        Write-Host "Keeping your custom 'roblox' MCP entry."
    }
    else {
        if ($existingRoblox -and $existingIsOurs) {
            $configuration.mcpServers.PSObject.Properties.Remove("roblox")
            Write-Host "roblox MCP removed (StudioMCP.exe not found; stale entry cleaned)."
        }
        else {
            Write-Host "roblox MCP skipped (Roblox Studio not found; VS Code remains available)."
        }
    }
}
catch {
    Write-Host "roblox MCP detection skipped: $($_.Exception.Message)"
}

# --- OS control defaults (v4.4.0) ---------------------------------------------
# Created ONLY when osControl is absent: an existing block is the user's own
# policy and is preserved exactly. Defaults are conservative - file access is
# rooted at Documents + Downloads, only two read-only git commands are
# pre-allowed, screenshot and synthetic input are OFF, and everything riskier
# goes through the extension approval prompt (approvalTimeoutSec).
if (-not $configuration.PSObject.Properties["osControl"]) {
    $roots = @()
    $documents = [Environment]::GetFolderPath("MyDocuments")
    if ($documents) { $roots += $documents }
    if ($env:USERPROFILE) { $roots += (Join-Path $env:USERPROFILE "Downloads") }
    $roots = @($roots | Select-Object -Unique)
    $osControl = [pscustomobject]@{
        enabled            = $true
        roots              = @($roots)
        shellAllow         = @("git status", "git diff")
        appAllow           = @("notepad", "explorer", "code")
        screenshot         = $false
        input              = $false
        approvalTimeoutSec = 120
        alwaysAllow        = @()
    }
    $configuration | Add-Member -MemberType NoteProperty -Name osControl -Value $osControl
    Write-Host "osControl defaults created (roots: $($roots -join '; '); screenshot/input off; approval required for risky actions)."
}

$json = ConvertTo-Json -InputObject $configuration -Depth 20
$utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($ConfigPath, "$json`n", $utf8WithoutBom)

Write-Host "Open a project in VS Code (default target), or open a place in Roblox Studio and pick the Roblox Studio target in the chat bar."
Write-Host "Kendali OS (target 'os') berjalan sepenuhnya lokal lewat tab extension: aksi berisiko wajib persetujuan Anda (approval) di extension, screenshot/input mati secara default, dan semua keputusan tercatat di logs\audit.jsonl."
