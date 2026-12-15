param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot "config.json"),
    [string]$RobloxVersionsPath = (Join-Path $env:LOCALAPPDATA "Roblox\Versions"),
    # v4.5.0 standalone: VS Code is purely optional, never required and never
    # the default target. Only this explicit switch registers a 'vscode'
    # entry; without it a fresh config has no vscode entry at all, and an
    # existing vscode entry from an older install is left completely alone.
    [switch]$EnableVsCode
)

$ErrorActionPreference = "Stop"

function Resolve-Python {
    # Find Python: py launcher, then python (excluding Windows Store stub).
    # Returns the command plus any prefix args (py needs "-3"), or $null.
    $py = Get-Command py -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py) { return [pscustomobject]@{ Command = $py.Source; PrefixArgs = @("-3") } }
    $python = Get-Command python.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*\WindowsApps\*" } | Select-Object -First 1
    if ($python) { return [pscustomobject]@{ Command = $python.Source; PrefixArgs = @() } }
    $python3 = Get-Command python3.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*\WindowsApps\*" } | Select-Object -First 1
    if ($python3) { return [pscustomobject]@{ Command = $python3.Source; PrefixArgs = @() } }
    return $null
}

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
    $python = Resolve-Python
    if (-not $python) { return $null }
    return [pscustomobject]@{ Command = $python.Command; Args = @(@($python.PrefixArgs) + @($script)) }
}

function Resolve-VsCodeLauncher {
    # Optional VS Code server (v4.5.0), only resolved when the user passes
    # -EnableVsCode. Canonical location is optional\vscode_mcp.py via
    # Python; an old install layout (vscode_mcp.py in the package root, or
    # vscode_mcp.exe) still works as a fallback.
    $scripts = @(
        (Join-Path $PSScriptRoot "optional\vscode_mcp.py"),
        (Join-Path $PSScriptRoot "vscode_mcp.py")
    )
    foreach ($script in $scripts) {
        if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { continue }
        $python = Resolve-Python
        if ($python) {
            return [pscustomobject]@{ Command = $python.Command; Args = @(@($python.PrefixArgs) + @($script)) }
        }
        break # script exists but no Python: fall through to the .exe below
    }
    $exe = Join-Path $PSScriptRoot "vscode_mcp.exe"
    if (Test-Path -LiteralPath $exe -PathType Leaf) {
        return [pscustomobject]@{ Command = $exe; Args = @() }
    }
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

# v4.5.0 standalone: OS control is the default and the only required
# server; memory stays optional. VS Code is NOT in this list at all - it is
# purely optional (see -EnableVsCode below), so a fresh config contains no
# vscode entry and an existing one is never touched by this loop.
$targets = @(
    # OS control (v4.4.0, standalone default since v4.5.0): required.
    # PythonOnly so a stale os_mcp.exe can never bypass the
    # policy/approval gate in bridge.py + os_policy.py.
    @{ Id = "os"; Name = "os_mcp"; Required = $true; PythonOnly = $true },
    @{ Id = "memory"; Name = "memory_mcp"; Required = $false }
)

foreach ($target in $targets) {
    $launcher = Resolve-Launcher -Name $target.Name -PythonOnly:([bool]$target.PythonOnly)
    $existing = $configuration.mcpServers.PSObject.Properties[$target.Id]

    if (-not $launcher) {
        if ($target.Required) {
            if ($target.PythonOnly) {
                throw "$($target.Name).py was not found next to this script, or no Python 3 was detected. Kendali OS (target default) wajib Python: install Python 3.8+ from python.org, or re-download the full release. VS Code is not required."
            }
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

# --- VS Code MCP (purely optional since v4.5.0) -------------------------------
# Without -EnableVsCode this block does nothing: no vscode entry is created,
# and an entry left over from an older install is preserved exactly as-is
# (the targets loop above no longer contains vscode, so nothing rewrites or
# removes it). With the switch, register optional\vscode_mcp.py via Python
# (old root vscode_mcp.py / vscode_mcp.exe as fallback); a custom user entry
# is still never overwritten. The popup toggle (bagian Lanjutan) does the
# same thing at runtime through the bridge.
if ($EnableVsCode) {
    $existingVsCode = $configuration.mcpServers.PSObject.Properties["vscode"]
    if ($existingVsCode -and -not (Test-OwnedEntry -Server $existingVsCode.Value -Name "vscode_mcp")) {
        Write-Host "Keeping your custom 'vscode' MCP entry (-EnableVsCode did not overwrite it)."
    }
    else {
        $vsCodeLauncher = Resolve-VsCodeLauncher
        if (-not $vsCodeLauncher) {
            throw "-EnableVsCode: optional\vscode_mcp.py was not found (and no old vscode_mcp.py / vscode_mcp.exe fallback), or no Python 3 was detected. Re-download the full v4.5.0 package and install Python 3.8+, or run without -EnableVsCode - kendali OS works fully without VS Code."
        }
        # Preserve env from our own previous entry (e.g. a pinned
        # ZS_WORKSPACE); command/args move to the optional layout.
        $vsCodeEnv = [pscustomobject]@{}
        if ($existingVsCode -and $existingVsCode.Value.env) { $vsCodeEnv = $existingVsCode.Value.env }
        $vsCodeEntry = [pscustomobject]@{
            command = $vsCodeLauncher.Command
            args    = @($vsCodeLauncher.Args)
            env     = $vsCodeEnv
        }
        if ($existingVsCode) {
            $configuration.mcpServers.vscode = $vsCodeEntry
        }
        else {
            Add-Member -InputObject $configuration.mcpServers -MemberType NoteProperty -Name "vscode" -Value $vsCodeEntry
        }
        Write-Host "vscode MCP configured (optional): $($vsCodeLauncher.Command) $($vsCodeLauncher.Args -join ' ')"
    }
}

# --- Roblox Studio MCP (optional target, reactivated 2026-12-15) -------------
# Studio installs its MCP executable under a version-* folder that changes on
# every Studio update, so re-detect it on every start.bat run. The entry is
# only written when StudioMCP.exe is found; a custom user entry (command
# basename other than StudioMCP.exe) is never overwritten, and a stale
# StudioMCP.exe entry is removed when Studio is no longer installed.
# Roblox is optional: never throw here, the rest of setup (kendali OS
# default included) must keep working whether Studio is installed or not.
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
            Write-Host "roblox MCP skipped (Roblox Studio not found; kendali OS tetap tersedia)."
        }
    }
}
catch {
    Write-Host "roblox MCP detection skipped: $($_.Exception.Message)"
}

# --- OS control defaults (v4.4.0; appAllow without "code" since v4.5.0) -------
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
        # No "code" here: v4.5.0 is standalone without VS Code, so the
        # editor is not pre-allowed. Existing osControl blocks are the
        # user's own policy and are never rewritten by this default.
        appAllow           = @("notepad", "explorer")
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

Write-Host "Kendali OS (target 'os') adalah default standalone dan berjalan sepenuhnya lokal lewat tab extension, tanpa VS Code: aksi berisiko wajib persetujuan Anda (approval) di extension, screenshot/input mati secara default, dan semua keputusan tercatat di logs\audit.jsonl."
Write-Host "VS Code murni opsional: aktifkan lewat toggle VS Code di bagian Lanjutan popup extension, atau jalankan setup-config.ps1 -EnableVsCode. Tanpa itu tidak ada entry vscode baru yang dibuat; entry vscode lama di config Anda (bila ada) dibiarkan apa adanya."
