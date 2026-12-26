# 随包运行时与第三方组件

本目录随 `chunfeng-web` 扩展分发，供 Windows x64 上的春风服务直接使用。

## CPython 3.12.10 embeddable

- 文件：`python/python.exe`、`python/python312.zip` 等
- 来源：https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip
- 许可：Python Software Foundation License Version 2；全文见 `licenses/python-3.12.10.txt`（原始文件名 `python/LICENSE.txt`）。

## bleak 3.1.0

- 用途：DK-PTPRO / BLE 设备访问
- 许可：MIT；全文见 `licenses/bleak-license.txt`
- 依赖：
  - `typing_extensions 4.16.0` —— PSF-2.0；见 `licenses/typing_extensions-license.txt`
  - `winrt-runtime 4.2.1` —— MIT；见 `licenses/winrt_runtime-license.txt`
  - `winrt-Windows.Devices.Bluetooth`、`winrt-Windows.Devices.Bluetooth.Advertisement`、`winrt-Windows.Devices.Bluetooth.GenericAttributeProfile`、`winrt-Windows.Devices.Enumeration`、`winrt-Windows.Devices.Radios`、`winrt-Windows.Foundation`、`winrt-Windows.Foundation.Collections`、`winrt-Windows.Storage.Streams`（版本 4!10.0.28000.3231）—— MIT；许可全文见 `licenses/winrt_*.txt`。

## 说明

- `bleak` 包中仅保留 Windows 运行所需的后端文件，Linux/macOS/Android 专用后端与 `__pycache__` 未打入，以减少体积和路径长度。
- 具体版本可由随包 Python 执行 `importlib.metadata.version(...)` 核对；安装清单见 `runtime/requirements-lock.txt`。
