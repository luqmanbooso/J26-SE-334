# ===============================================================================
# HEART Studio - Lightweight Android Emulator & AVD Prerequisite Bootstrapper
# Installs cmdline-tools, platform-tools, emulator, and HEART_Light_AVD (API 33)
# automatically if missing. Skips immediately (<1s) when an AVD already exists.
# ===============================================================================
$ErrorActionPreference = "Continue"

$LogDir = Join-Path $env:LOCALAPPDATA "HEART_Studio"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$LogFile = Join-Path $LogDir "avd_setup.log"

function Write-Step {
    param([string]$Msg, [string]$Color = "Cyan")
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    "$ts | $Msg" | Out-File -FilePath $LogFile -Append -Encoding UTF8
    Write-Host $Msg -ForegroundColor $Color
}

Write-Step "=== HEART Studio: Checking Android Emulator & AVD Prerequisites ===" "Cyan"

$SdkRoot = Join-Path $env:LOCALAPPDATA "Android\Sdk"
if ($env:ANDROID_HOME -and (Test-Path $env:ANDROID_HOME)) {
    $SdkRoot = $env:ANDROID_HOME
} elseif ($env:ANDROID_SDK_ROOT -and (Test-Path $env:ANDROID_SDK_ROOT)) {
    $SdkRoot = $env:ANDROID_SDK_ROOT
}

$EmuBin = Join-Path $SdkRoot "emulator\emulator.exe"
if (Test-Path $EmuBin) {
    try {
        $avds = & $EmuBin -list-avds 2>$null | Where-Object { $_ -and ($_ -notmatch "^INFO") }
        if ($avds -and $avds.Count -gt 0) {
            Write-Step "Android Emulator & AVD already installed ($(($avds -join ', '))) — ready!" "Green"
            exit 0
        }
    } catch {
        Write-Step "Warning: could not query existing AVDs: $($_.Exception.Message)" "Yellow"
    }
}

Write-Step "No ready AVD found. Setting up lightweight Android 13 (API 33) emulator without Android Studio..." "Yellow"

try {
    # 1. Ensure Java 17 (required by Android sdkmanager/avdmanager)
    $javaExe = Get-Command java.exe -ErrorAction SilentlyContinue
    if (-not $javaExe) {
        Write-Step "[1/4] Installing Eclipse Temurin JDK 17 via winget..." "Yellow"
        winget install EclipseAdoptium.Temurin.17.JDK --silent --accept-package-agreements --accept-source-agreements 2>&1 | Out-File -FilePath $LogFile -Append
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    } else {
        Write-Step "[1/4] Java runtime already available: $($javaExe.Source)" "Green"
    }

    # 2. Download official Google Android Command-Line Tools
    $CmdToolsLatest = Join-Path $SdkRoot "cmdline-tools\latest"
    $SdkManager = Join-Path $CmdToolsLatest "bin\sdkmanager.bat"
    $AvdManager = Join-Path $CmdToolsLatest "bin\avdmanager.bat"
    if (-not (Test-Path $SdkManager)) {
        Write-Step "[2/4] Downloading official Google Android Command-Line Tools..." "Yellow"
        New-Item -ItemType Directory -Path (Join-Path $SdkRoot "cmdline-tools") -Force | Out-Null
        $ZipPath = Join-Path $env:TEMP "android_cmdline_tools.zip"
        $TmpExtract = Join-Path $env:TEMP "android_cmdline_extract"
        $Url = "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $Url -OutFile $ZipPath -UseBasicParsing -TimeoutSec 180
        if (Test-Path $TmpExtract) { Remove-Item $TmpExtract -Recurse -Force }
        Expand-Archive -Path $ZipPath -DestinationPath $TmpExtract -Force
        if (Test-Path $CmdToolsLatest) { Remove-Item $CmdToolsLatest -Recurse -Force }
        Move-Item -Path (Join-Path $TmpExtract "cmdline-tools") -Destination $CmdToolsLatest -Force
        Remove-Item $ZipPath -Force -ErrorAction SilentlyContinue
        Remove-Item $TmpExtract -Recurse -Force -ErrorAction SilentlyContinue
        Write-Step "      Installed cmdline-tools to $CmdToolsLatest" "Green"
    } else {
        Write-Step "[2/4] Android cmdline-tools already present." "Green"
    }

    # 3. Install platform-tools, emulator, and lightweight Android 13 (API 33) Google APIs image
    Write-Step "[3/4] Accepting licenses & installing emulator + Android 13 (API 33) lightweight image..." "Yellow"
    $SysImg = "system-images;android-33;google_apis;x86_64"
    $YesLines = ("y`n" * 20)
    $YesLines | & $SdkManager "--sdk_root=$SdkRoot" --licenses 2>&1 | Out-File -FilePath $LogFile -Append
    $YesLines | & $SdkManager "--sdk_root=$SdkRoot" "platform-tools" "emulator" "platforms;android-33" $SysImg 2>&1 | Out-File -FilePath $LogFile -Append

    # 4. Create lightweight HEART_Light_AVD (720x1600, 2048MB RAM, no Play Store bloat)
    Write-Step "[4/4] Creating HEART_Light_AVD (720x1600, 2048MB RAM)..." "Yellow"
    "no`n" | & $AvdManager create avd -n "HEART_Light_AVD" -k $SysImg -d "pixel_4" --force 2>&1 | Out-File -FilePath $LogFile -Append

    $AvdCfg = Join-Path $env:USERPROFILE ".android\avd\HEART_Light_AVD.avd\config.ini"
    if (Test-Path $AvdCfg) {
        $cfg = Get-Content $AvdCfg -Raw
        $overrides = @{
            "hw.ramSize" = "2048"
            "hw.lcd.width" = "720"
            "hw.lcd.height" = "1600"
            "hw.lcd.density" = "280"
            "hw.gpu.enabled" = "yes"
            "hw.gpu.mode" = "auto"
        }
        foreach ($k in $overrides.Keys) {
            $pattern = "(?m)^" + [regex]::Escape($k) + "=.*$"
            if ($cfg -match $pattern) {
                $cfg = [regex]::Replace($cfg, $pattern, "$k=$($overrides[$k])")
            } else {
                $cfg = $cfg.TrimEnd() + "`r`n$k=$($overrides[$k])`r`n"
            }
        }
        Set-Content -Path $AvdCfg -Value $cfg -Encoding UTF8
    }

    [System.Environment]::SetEnvironmentVariable("ANDROID_HOME", $SdkRoot, "User")
    Write-Step "=== HEART_Light_AVD setup completed cleanly! ===" "Green"
    exit 0
} catch {
    Write-Step "AVD auto-setup skipped/incomplete (offline or network error): $($_.Exception.Message)" "Yellow"
    Write-Step "Note: HEART Studio still works immediately with any USB Android phone via bundled platform-tools." "Cyan"
    exit 0
}
