# extractAI installer for Windows.
#
#   irm https://aiwebscraping.com/install.ps1 | iex
#
# It asks a few questions (page types, processor, how pages are opened) and downloads what you chose.
# To answer them up front, for scripts and AI agents:
#
#   & ([scriptblock]::Create((irm https://aiwebscraping.com/install.ps1))) --yes --types product,article
#
# Everything goes into one folder, .extractai in your user folder (EXTRACTAI_HOME moves it): its own Python, the program
# and the models. Only the command itself lives elsewhere, in .local\bin, which is added to your PATH. No administrator
# rights. Remove it all with: extractai uninstall

& {
    param([string[]] $Answers)
    trap { if ($_.Exception.Message -eq 'extractAI: stopped') { break } }
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'    # its progress bar makes downloads many times slower

    $Version = '1.0.0'
    $WheelSha256 = 'e48d7c4291d927cfe216b77f155f1bd00610072d75409c506eb60dab8aa0b842'
    $WheelUrl = "https://github.com/scrape-do/extractAI/releases/download/v$Version/extractai-$Version-py3-none-any.whl"
    $UvVersion = '0.14.0'

    function Stop-Install([string] $Why, [string] $Hint) {
        Write-Host "`nextractAI was not installed: $Why" -ForegroundColor Red
        if ($Hint) { Write-Host $Hint }
        throw 'extractAI: stopped'
    }
    function Get-File([string] $Url, [string] $Path, [string] $Sha256) {
        try { Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Path }
        catch { Stop-Install "$Url could not be downloaded." 'Check your connection and run the command again.' }
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash -ne $Sha256) {
            Stop-Install "the download of $(Split-Path $Path -Leaf) is damaged (its checksum does not match)." 'Run the command again.'
        }
    }

    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64' -or $env:PROCESSOR_ARCHITEW6432 -eq 'ARM64') {
        Stop-Install 'PyTorch has no build for Windows on ARM.' 'Use the Docker image instead: https://github.com/scrape-do/extractAI/blob/main/docs/docker.md'
    }
    if (-not [Environment]::Is64BitOperatingSystem) { Stop-Install 'a 64-bit Windows is needed.' }
    $Target = 'x86_64-pc-windows-msvc'
    $UvSha256 = '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'

    $Root = if ($env:EXTRACTAI_HOME) { $env:EXTRACTAI_HOME } else { Join-Path $HOME '.extractai' }
    New-Item -ItemType Directory -Force -Path (Join-Path $Root 'bin') | Out-Null
    $Root = (Resolve-Path -LiteralPath $Root).Path
    $Uv = Join-Path $Root 'bin\uv.exe'
    $Python = Join-Path $Root 'venv\Scripts\python.exe'
    $Program = Join-Path $Root 'venv\Scripts\extractai.exe'
    $Temp = Join-Path $Root 'cache\installer'
    New-Item -ItemType Directory -Force -Path $Temp | Out-Null
    $env:UV_CACHE_DIR = Join-Path $Root 'cache'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Root 'python'
    $env:UV_NO_CONFIG = '1'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:EXTRACTAI_HOME = $Root

    if (Test-Path -LiteralPath (Join-Path $Root 'install.json')) { Write-Host "Updating extractAI in $Root (models and settings stay)" }
    else { Write-Host "Installing extractAI $Version into $Root" }

    $Have = if (Test-Path -LiteralPath $Uv) { (& $Uv --version).Split(' ')[1] } else { '' }
    if ($Have -ne $UvVersion) {
        $Zip = Join-Path $Temp 'uv.zip'
        Get-File "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-$Target.zip" $Zip $UvSha256
        Expand-Archive -LiteralPath $Zip -DestinationPath (Join-Path $Temp 'uv') -Force
        Copy-Item -LiteralPath (Join-Path $Temp 'uv\uv.exe') -Destination $Uv -Force
    }
    if (-not (Test-Path -LiteralPath $Python)) {
        & $Uv venv --quiet --python 3.13 (Join-Path $Root 'venv')
        if ($LASTEXITCODE) { Stop-Install 'its own Python could not be installed.' 'The lines above say why.' }
    }

    if ($env:EXTRACTAI_WHEEL) { $Wheel = $env:EXTRACTAI_WHEEL }     # for testing a build before it is released
    else {
        $Wheel = Join-Path $Temp ($WheelUrl.Split('/')[-1])
        Get-File $WheelUrl $Wheel $WheelSha256
    }
    & $Uv pip install --quiet --python $Python --no-deps --reinstall $Wheel
    if ($LASTEXITCODE) { Stop-Install 'the program could not be installed.' 'If extractai is running, close it and run this again.' }
    $Stamp = '{{"version": "{0}", "installed": "{1}"}}' -f $Version, (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    [IO.File]::WriteAllText((Join-Path $Root 'install.json'), $Stamp)

    $Bin = Join-Path $HOME '.local\bin'
    New-Item -ItemType Directory -Force -Path $Bin | Out-Null
    Copy-Item -LiteralPath $Program -Destination (Join-Path $Bin 'extractai.exe') -Force
    # PATH is appended to as it is stored: the usual .NET call would replace every %VARIABLE% in it
    $Key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    $UserPath = [string]$Key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
    if (($UserPath -split ';' | ForEach-Object { [Environment]::ExpandEnvironmentVariables($_).TrimEnd('\') }) -notcontains $Bin) {
        $Key.SetValue('Path', ((@($UserPath.TrimEnd(';'), $Bin) | Where-Object { $_ }) -join ';'), 'ExpandString')
        [Environment]::SetEnvironmentVariable('EXTRACTAI_INSTALLED', $null, 'User')     # tells open programs that PATH changed
    }
    $Key.Close()
    if (($env:Path -split ';') -notcontains $Bin) { $env:Path += ";$Bin" }

    & $Program setup @Answers
} $args
