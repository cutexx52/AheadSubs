# Windows setup and support

[English](windows.md) | [简体中文](windows.zh-CN.md)

## Download and launch

Download an installer or portable archive from [Releases](https://github.com/cutexx52/AheadSubs/releases). Stable versions are intended for regular use; automatic previews let you try recent changes. After installation, launch from Start. For a portable build, extract the entire archive and run `AheadSubs.exe`. Keep the launcher and its runtime directories together.

Files start with `aheadsubs-v<version>-windows-x64`. `-setup.exe` is the installer, `-portable.zip` is the archive, and `-SHA256.txt` lists checksums.

- **Standard:** includes CPU dependencies and supports Qwen3-ASR on compatible Vulkan hardware.
- **CUDA:** includes `-cuda` in its filename and adds NVIDIA runtime libraries for faster-whisper and NLLB. A compatible NVIDIA driver is still required.

Packages include Python and a single LGPL FFmpeg/FFprobe build for probing and extracting audio from local media. Its corresponding source and rebuild instructions are available beside the binary release. Local speech recognition and translation models download during setup. Cloud processing uses provider credentials. Install the compatible GPU driver separately for GPU inference and the [Microsoft x64 Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) if prompted. See [build instructions](../packaging/README.md).

## Check for updates

The Windows desktop app checks GitHub for stable releases on startup and while it stays in the tray, at most once every 24 hours. Under **App settings → Software updates**, you can turn off automatic checks or select **Check for updates** at any time. If GitHub is unavailable, you can retry manually while the subtitle service continues to work.

When an update is available, you can read the release notes. For an installed copy, select **Download and install** and confirm to download the installer for the current standard or CUDA edition. You can cancel while it downloads. After verifying the download size and SHA-256 digest, AheadSubs stops the subtitle service and closes before starting Setup. If verification fails, retry or download the installer manually from the release page. After upgrading, open AheadSubs from the Start menu and start the subtitle service when needed.

For a portable copy, select **Download portable ZIP** to open the matching download in your browser. Stop and exit AheadSubs from the tray, extract the ZIP into a new directory, and run AheadSubs there. Settings, models, and cached subtitles still load from the existing user data directory. If your copy predates **Software updates**, upgrade manually once from [GitHub Releases](https://github.com/cutexx52/AheadSubs/releases).

Automatic updates follow stable releases only; scheduled previews are optional downloads from Releases.

## Choose your processing route

- **Fully local:** install a local speech model and NLLB from Local models (本地模型); apply the preset and select your languages. No API key is needed after model downloads.
- **Hybrid:** install a local speech model, save a cloud translation key under Cloud models (云端模型), then select that recognizer and cloud translator on Subtitles (字幕).
- **Cloud recognition and translation:** save provider credentials, choose supported cloud ASR and translation models, and apply. Audio segments and text are sent to the selected providers; local extraction and speech detection still run.

Use Players (播放器) → One-click setup (一键配置), restart the player, then enable look-ahead. The [README](../README.md) gives the shortest setup paths; [providers](providers.md) explains credentials and model combinations.

## Supported systems

| System | Scope |
| --- | --- |
| Windows 11 x64 | Primary release validation target. |
| Windows 10 22H2 x64 | Installer minimum only; installation and real playback have not been independently validated. Prefer a Windows version still receiving support. |
| Windows ARM64 | No native package; x64 emulation is unverified. |
| 32-bit Windows, Windows 7/8.1, S Mode | Outside the current release and validation scope. |

Both packages support [Cohere and Japanese Parakeet](providers.md#cohere-and-parakeet) on CPU or Vulkan. CPU can also run faster-whisper and NLLB. Qwen3-ASR depends on hardware and drivers supported by its Vulkan runtime; CTranslate2 NVIDIA mode uses CUDA 12 libraries. Launching successfully and sustaining multiple real-time sessions are different tests. See [performance](performance.md).

## Source fallback and upgrades

For source use, install Python 3.11+, FFmpeg and ffprobe, then run `AheadSubs.pyw`. See [contributing](contributing.md) for commands.

Both installer and portable editions store settings, models and subtitle caches under `%LOCALAPPDATA%\AheadSubs` on a clean profile. Existing installations keep using `%LOCALAPPDATA%\Subtitle Relay` when the AheadSubs data folder does not exist. Exit the resident helper from the tray before replacing application files.

Both variants include `cli/aheadsubs.exe`. Use the desktop Integrations page to install CLI access or copy MCP configuration. See [Agent integrations](automation.md).
