// DC-CAM 板级引脚表 —— 以 2026-11-21 重新导出的 Protel 网表 + PCB 焊盘为准
// 板卡：DC-CAM v1.1（U7 7 脚 / U6 重排 / SCCB 上拉 / H1 25.4mm）
#pragma once

#define DC_BOARD_NAME "v1.1"

// CH343 UART（UART0）
#define DC_UART_NUM 0
#define DC_UART_TX 43
#define DC_UART_RX 44
#define DC_UART_BAUD 921600

// LCD（ST7789 1.3"，U7 7 脚；pad7=3V3 背光常亮）
#define DC_LCD_SCLK 40
#define DC_LCD_MOSI 41
#define DC_LCD_RST 42
#define DC_LCD_DC 2
#define DC_LCD_W 240
#define DC_LCD_H 240

// OV2640（U6 2×9；模块自带晶振，无 XCLK/PWDN/RESET 引线）
#define DC_CAM_PIN_SIOD 14
#define DC_CAM_PIN_SIOC 13
#define DC_CAM_PIN_VSYNC 12
#define DC_CAM_PIN_HREF 11
#define DC_CAM_PIN_PCLK 17
#define DC_CAM_PIN_D0 6
#define DC_CAM_PIN_D1 10
#define DC_CAM_PIN_D2 7
#define DC_CAM_PIN_D3 9
#define DC_CAM_PIN_D4 15
#define DC_CAM_PIN_D5 8
#define DC_CAM_PIN_D6 16
#define DC_CAM_PIN_D7 18
#define DC_CAM_PIN_XCLK -1
#define DC_CAM_PIN_PWDN -1
#define DC_CAM_PIN_RESET -1

// INMP441（U8 1×6：1=3V3 2=GND 3=SD 4=SCK 5=WS 6=GND/L-R）
#define DC_MIC_WS 48
#define DC_MIC_SCK 47
#define DC_MIC_SD 21
