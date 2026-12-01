# DC-CAM 固件（有线链路版）

ESP-IDF v5.4.2 工程：ESP32-S3 + OV2640（杜邦线）+ CH343 UART 数据链路。
协议见 [PROTOCOL.md](PROTOCOL.md)。

## 硬件前提（v1.1 载板，2026-11-21 网表）

- 摄像头插座 U6 已按网表重排（1 GND / 2 NC / 3 PCLK / 4 D7 … 12 3V3 / 13 SDA / 14 HREF / 15 SCL / 16 VSYNC / 17 GND / 18 3V3）。**插模块前先对丝印**；若不是这个序，改用杜邦线按网表接。
- 屏插 U7（7 脚）：pad7 固定接 3V3，背光常亮，不需要 GPIO。
- USB 线插核心板的 **COM 口（CH343）**，不是另一个 USB 口。

## 引脚（v1.1，来源：2026-11-21 导出的 Protel 网表 + PCB 焊盘）

| 功能 | GPIO |
|---|---|
| UART0 TX / RX（CH343） | 43 / 44 |
| LCD SCLK / MOSI / RST / DC | 40 / 41 / 42 / 2 |
| LCD CS（仅 2.4″ 屏 H4） | 5 |
| CAM SIOC / SIOD | 13 / 14 |
| CAM VSYNC / HREF / PCLK | 12 / 11 / 17 |
| CAM D0–D7 | 6, 10, 7, 9, 15, 8, 16, 18 |
| MIC WS / SCK / SD | 48 / 47 / 21 |

## 编译

```powershell
cd C:\ETO\CBP\web\DaChuang-FLCFZ\firmware
$env:IDF_TOOLS_PATH = 'C:\Espressif\tools'
$env:IDF_GITHUB_ASSETS = 'dl.espressif.cn/github_assets'
. C:\Espressif\frameworks\esp-idf-v5.4.2\export.ps1

idf.py set-target esp32s3   # 首次
idf.py build
```

## 烧录

```powershell
idf.py -p COM4 flash
```

- 看日志用 `idf.py -p COM4 monitor -b 921600`（**启动阶段仍是 115200，应用起来后会切到 921600**，所以 boot 日志可能是乱码，属正常）。
- **浏览器要连串口前必须先退出 monitor**（串口独占）。
- 若屏幕不亮属正常（本固件不初始化 LCD）。

## 已知环境坑

| 现象 | 处理 |
|---|---|
| GCC ICE（`esp_lcd_panel_rgb.c` 段错误） | `$env:IDF_CCACHE_ENABLE=0` 后重编 |
| `idf.py build -j 4` 报无此参数 | 不要传 `-j`，用默认并行度 |
| GitHub 拉取失败 | 用 `components.espressif.com`（组件管理器可达）；IDF 本体走 `dl.espressif.cn` 镜像 |
| 控制台无输出 | 确认 `CONFIG_ESP_CONSOLE_UART_DEFAULT=y`（不是 USB-Serial-JTAG），板子插的是 CH343 的 COM 口 |

## 目录

```
firmware/
  main/                 app 逻辑（指令分发、拍照、推流）
  components/dc_proto/  帧编解码 + CRC16
  components/dc_link/   UART0 收发 + 日志抑制
  components/dc_cam/    OV2640 封装
  components/dc_board/  v1 引脚表
```
