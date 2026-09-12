[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$python = Get-Command python -ErrorAction SilentlyContinue
$launcher = Get-Command py -ErrorAction SilentlyContinue
if ($python) {
    & $python.Source (Join-Path $PSScriptRoot 'validate.py')
} elseif ($launcher) {
    & $launcher.Source -3 (Join-Path $PSScriptRoot 'validate.py')
} else {
    throw 'Python 3 is required for offline validation.'
}
exit $LASTEXITCODE
