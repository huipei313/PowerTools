# Runs one scheduled RadarFlow prompt through the Claude Code CLI.
# Preview only unless -Execute is given. Kept ASCII-only: PowerShell 5.1 misreads UTF-8 scripts without a BOM.
param(
    [Parameter(Mandatory = $true)][string]$PromptFile,
    [string]$ClaudePath = 'claude',
    [switch]$Execute
)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$prompt = Get-Content -LiteralPath $PromptFile -Raw -Encoding UTF8
$tools = 'Workflow,WebSearch,WebFetch,Read,Write,Bash(uv run radarflow:*)'

if (-not $Execute) {
    Write-Output "[preview] project: $project"
    Write-Output "[preview] command: $ClaudePath -p --allowedTools `"$tools`""
    Write-Output "[preview] prompt characters: $($prompt.Length)"
    exit 0
}

if (-not (Get-Command $ClaudePath -ErrorAction SilentlyContinue)) {
    Write-Output "Claude CLI not found: $ClaudePath"
    exit 127
}

# Without this, PowerShell 5.1 pipes non-ASCII text to native programs as '?'.
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
Set-Location -LiteralPath $project
$ErrorActionPreference = 'Continue'
$prompt | & $ClaudePath -p --allowedTools $tools
exit $LASTEXITCODE
