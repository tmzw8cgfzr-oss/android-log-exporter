# Android Log Exporter

English | [简体中文](README_CN.md) | [繁體中文](README_TW.md)

This is a desktop utility for exporting Android device logs over ADB. It supports selecting log types, configuring device paths, storing local archives, and running scheduled exports at a chosen interval. Before an export, the utility checks whether ADB is available and whether a device is connected, then displays the result of each operation in the runtime log. Multiple independent project profiles are supported, with each profile storing its own log selections and device paths; configuration data is stored in a local JSON file.

The public repository contains generic placeholders only. It does not include real project names, proprietary log types, production device paths, or captured log files. The example configuration is:

```text
Project: Example Project
Log A:   /example/device/logs/log_a
Log B:   /example/device/logs/log_b
```

Replace the example project name and device paths locally for your own environment. Do not commit internal project identifiers, proprietary package names, production log paths, customer data, or exported log files to the public repository.

## Features

- Export one or more log sources with `adb pull` or a temporary tar archive created on the device.
- Keep multiple project profiles with independent log selections and device paths.
- Check ADB availability and connected-device status before exporting.
- Choose a local destination and review step-by-step runtime progress.
- Run an immediate export or configure a recurring export interval.
- Use only the Python standard library with no additional Python runtime dependencies.
- Run ADB commands in a background thread without blocking the desktop UI.
- Keep the Tkinter desktop UI as a fallback implementation.

## Requirements

- Python 3.8 or later
- Android Platform Tools with `adb` available on `PATH`
- An Android device with USB debugging enabled

Verify the setup with:

```bash
adb version
adb devices
```

## Usage

### 1. Install the prerequisites

Install Python 3.8 or later and Android Platform Tools. Make sure the `adb` command is available on `PATH`:

```bash
adb version
```

### 2. Connect and verify the device

Enable USB debugging on the Android device, connect it to the computer, and verify the connection:

```bash
adb devices
```

The device should appear with the status `device`. If it is shown as `unauthorized`, unlock the device and accept the USB debugging prompt.

### 3. Start the application

Run the Tkinter desktop application from the project directory:

```bash
python main.py
```

On Windows, `build_windows.bat` can be used to create a standalone executable in `dist/RoadLogExporter.exe`.

### 4. Configure a project

The first launch contains an `Example Project` and generic example log types. Replace the example project name and device paths with values from your own environment. These values are placeholders and will not export real logs until they are changed.

Use `Add Project` to create another project. A new project starts with two example log types and empty device paths. Switching projects saves and restores each project's log selections and paths.

### 5. Select logs and export

1. Check the log types you want to export.
2. Enter the corresponding device path for every selected log type.
3. Choose a local destination directory with `Browse...`.
4. Click `Immediate Export`.
5. Follow the progress and error details in the runtime log.

Directory sources are copied with `adb pull`. Other sources are temporarily archived on the device, pulled to the selected local directory, and reported in the runtime log.

### 6. Schedule recurring exports

Set an interval between 5 and 120 minutes, then click `Start Schedule`. The button changes to `Stop Schedule` while scheduling is active. A scheduled export uses the currently selected project, log types, paths, and local destination.

### 7. Manage log types

Use `Add Log Type` to add a custom log name and device path to the current project. To remove types, click `Delete Log Types`, select the rows to remove, and confirm with `Delete`. A deleted type can be restored with the five-second `Undo Delete` action.

`Clear Directory Logs` lets you select directories for cleanup. The public example records the selected paths and prompts for manual handling; it does not automatically perform a batch delete on the device.

### 8. Configuration and troubleshooting

Settings are saved locally in a JSON configuration file. If export is unavailable, check the ADB status, device connection, selected log checkboxes, device paths, and local destination. The runtime log shows the command progress and any ADB error returned by the device.
