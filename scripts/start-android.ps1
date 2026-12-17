param(
    [ValidateSet('Usb', 'Wifi')][string]$Mode = 'Usb',
    [string]$Device,
    [string]$LanAddress,
    [int]$ConsolePort = 18080,
    [int]$MetroPort = 8081
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$localServer = "http://127.0.0.1:$ConsolePort"
try {
    $config = Invoke-RestMethod "$localServer/api/v1/config" -TimeoutSec 5
    if (!$config.codePrefix) { throw 'Invalid Doorstep response' }
} catch {
    throw "Doorstep is unavailable at $localServer. Start the disposable Compose stack from docs/development.md or pass -ConsolePort for your running stack."
}
if (Get-NetTCPConnection -LocalPort $MetroPort -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $MetroPort is already in use. Stop the old Metro session or choose -MetroPort."
}
$expo = Join-Path $repo 'node_modules/expo/bin/cli'
$version = (Get-Content (Join-Path $repo 'node_modules/expo/package.json') -Raw | ConvertFrom-Json).version
$sdk = $version.Split('.')[0]
Write-Host "Use Expo Go for SDK $sdk. See https://expo.dev/go"
if ($Mode -eq 'Usb') {
    $adb = (Get-Command adb -ErrorAction SilentlyContinue).Source
    if (!$adb) {
        $adb = @(
            "$env:ANDROID_HOME/platform-tools/adb.exe"
            "$env:LOCALAPPDATA/Android/Sdk/platform-tools/adb.exe"
            "$repo/build/android-tools/platform-tools/adb.exe"
        ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    }
    if (!$adb) { throw 'Install Android Platform-Tools or add adb to PATH.' }
    $devices = @(& $adb devices | ForEach-Object {
        if ($_ -match '^([^\s]+)\s+device$') { $Matches[1] }
    })
    if (!$Device -and $devices.Count -eq 1) { $Device = $devices[0] }
    if (!$Device -or $Device -notin $devices) {
        throw "Connect and unlock a phone, enable USB debugging and approve this PC. Use -Device if several are connected. Authorized devices: $($devices -join ', ')"
    }
    foreach ($port in $ConsolePort, $MetroPort) {
        & $adb -s $Device reverse "tcp:$port" "tcp:$port"
        if ($LASTEXITCODE) { throw "Could not forward port $port to $Device." }
    }
    & $adb -s $Device reverse --list
    Write-Host "Open in Expo Go: exp://127.0.0.1:$MetroPort"
    Write-Host "Connect to Doorstep: $localServer"
} elseif (!$LanAddress -or $LanAddress -notin @(Get-NetIPAddress -AddressFamily IPv4 | Select-Object -ExpandProperty IPAddress) -or $LanAddress -like '127.*') {
    throw 'Pass -LanAddress with the Wi-Fi IPv4 address of this PC on your trusted test network.'
}
Write-Host 'Press Ctrl+C to stop Metro and any temporary Wi-Fi listener.'
$env:EXPO_PUBLIC_API_ORIGIN = if ($Mode -eq 'Usb') { $localServer } else { "http://${LanAddress}:$ConsolePort" }
$env:EXPO_NO_TYPESCRIPT_SETUP = '1'
Push-Location (Join-Path $repo 'apps/mobile')
try {
    Write-Host "Connect to Doorstep (scan inside Doorstep): $env:EXPO_PUBLIC_API_ORIGIN"
    node -e "require('qrcode').toString(process.env.EXPO_PUBLIC_API_ORIGIN,{type:'terminal',small:true}).then(console.log).catch(console.error)"
    Write-Host 'Scan the next QR in Expo Go to open the app.'
    if ($Mode -eq 'Usb') {
        node $expo start --go --localhost --port $MetroPort
    } else {
        node (Join-Path $PSScriptRoot 'android-wifi.mjs') $LanAddress $ConsolePort $MetroPort $expo
    }
    if ($LASTEXITCODE) { throw 'Expo exited with an error.' }
} finally {
    Pop-Location
    Remove-Item Env:EXPO_PUBLIC_API_ORIGIN, Env:EXPO_NO_TYPESCRIPT_SETUP -ErrorAction SilentlyContinue
}
