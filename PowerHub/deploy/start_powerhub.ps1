param(
    [string]$BindHost,
    [int]$Port,
    [string]$Domain,
    [string[]]$ExtraDomain = @()
)

$ErrorActionPreference = "Stop"

# Only pass what was given, so powerhub.yaml and POWERHUB_* variables stay in effect.
$argsList = @("run", "powerhub", "serve")
if ($PSBoundParameters.ContainsKey("BindHost")) { $argsList += @("--host", $BindHost) }
if ($PSBoundParameters.ContainsKey("Port")) { $argsList += @("--port", "$Port") }
if ($PSBoundParameters.ContainsKey("Domain")) { $argsList += @("--domain", $Domain) }
foreach ($d in ($ExtraDomain -split ",")) {
    if ($d.Trim()) { $argsList += @("--extra-domain", $d.Trim()) }
}

Write-Host "Starting PowerHub: uv $($argsList -join ' ')"
Push-Location (Split-Path -Parent $PSScriptRoot)
$global:LASTEXITCODE = 1  # Stays 1 when uv is missing.
try {
    # uv reports progress on stderr, which PowerShell 5.1 treats as an error once output is redirected.
    $ErrorActionPreference = "Continue"
    & uv @argsList
} finally { Pop-Location }
exit $global:LASTEXITCODE
