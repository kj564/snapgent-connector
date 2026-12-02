param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot "config.json")
)

$ErrorActionPreference = "Stop"

function Resolve-Launcher {
    param([string]$Name)
    # 1. Prefer .exe (works without Python, original behavior)
    $exe = Join-Path $PSScriptRoot "$Name.exe"
    if (Test-Path -LiteralPath $exe -PathType Leaf) {
        return [pscustomobject]@{ Command = $exe; Args = @() }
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
    @{ Id = "memory"; Name = "memory_mcp"; Required = $false }
)

foreach ($target in $targets) {
    $launcher = Resolve-Launcher -Name $target.Name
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

$json = ConvertTo-Json -InputObject $configuration -Depth 20
$utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($ConfigPath, "$json`n", $utf8WithoutBom)

Write-Host "Open a project in VS Code before starting the agent from the chat bar."
