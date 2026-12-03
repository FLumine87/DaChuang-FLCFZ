# DC-CAM 有线链路协议 v0.1

> 传输：CH343 UART（ESP32-S3 UART0，921600 8N1，无流控）
> 同一套帧用于后续 BLE / WiFi；换传输层不改协议。

## 1. 帧格式

| 偏移 | 长度 | 字段 | 说明 |
|---|---|---|---|
| 0 | 2 | MAGIC | `0x46 0x4C`（ASCII `F` `L`） |
| 2 | 1 | VER | 固定 `0x01` |
| 3 | 1 | TYPE | 见下表 |
| 4 | 2 | SEQ | 小端；主机每发一条 CMD 自增，设备原样回填 |
| 6 | 2 | LEN | 小端，载荷长度（0–2048） |
| 8 | LEN | PAYLOAD | 控制帧为 UTF-8 JSON；媒体帧为裸二进制 |
| 8+LEN | 2 | CRC16 | 小端，CCITT-FALSE（init `0xFFFF`，poly `0x1021`），覆盖 `VER..PAYLOAD` |

- 单帧最大 `8 + 2048 + 2 = 2058` 字节。
- 控制帧 JSON **必须单行、无多余空格**（固件用 cJSON 紧凑输出）。
- 接收端策略：逐字节找 MAGIC → 校验 VER / LEN ≤ 2048 / CRC → 不合格就右移 1 字节重扫。日志文本会被自动跳过。

## 2. 类型

| TYPE | 值 | 方向 | 载荷 |
|---|---|---|---|
| `HELLO` | 0x01 | 设备→主机 | JSON，连接后主动发一次 |
| `CMD` | 0x02 | 主机→设备 | JSON 指令 |
| `ACK` | 0x03 | 设备→主机 | JSON 应答，`seq` 对应指令 |
| `STATUS` | 0x04 | 设备→主机 | JSON 状态；`seq=0` 表示设备主动心跳 |
| `IMG_BEGIN` | 0x10 | 设备→主机 | JSON 图像元信息 |
| `IMG_CHUNK` | 0x11 | 设备→主机 | 裸 JPEG 分片，默认 1024 B |
| `AUDIO_BEGIN` | 0x20 | 设备→主机 | JSON 音频元信息（PCM） |
| `AUDIO_CHUNK` | 0x21 | 设备→主机 | 裸 PCM 分片，默认 1024 B |

## 3. 载荷定义

### HELLO

```json
{"fw":"0.1.0","board":"v1.1","caps":["cam","mic"],"chunk":1024,"baud":921600}
```

### CMD

| cmd | 参数 | 说明 |
|---|---|---|
| `ping` | — | 连通性测试，只回 ACK |
| `status` | — | 回 ACK + STATUS |
| `capture` | `w`(默认320) `h` `q`(1–63，默认12) | 单张拍照：ACK 后跟 IMG_BEGIN/IMG_CHUNK |
| `stream` | `on`(0/1) `fps`(1–10) | 实时画面开关；打开后设备持续推 IMG_* |
| `record` | `sec`(1–10，默认5) | 录一段音频；ACK 后推 AUDIO_BEGIN/AUDIO_CHUNK |

```json
{"cmd":"capture","w":320,"h":240,"q":12}
{"cmd":"stream","on":1,"fps":2}
```

### ACK

```json
{"seq":3,"ok":1}
{"seq":3,"ok":0,"err":"cam"}
```

`err` 取值：`json` / `cmd` / `unknown` / `cam`（相机初始化失败）/ `grab`（抓帧或发送失败）。

### STATUS

```json
{"seq":0,"fw":"0.1.0","board":"v1.1","up":12345,"heap":123456,"mode":"idle",
 "stream":0,"fps":6,"frames":12,"drops":0,"chunk":1024,"baud":921600,
 "cam":true,"lcd":true,"mic":true,"rec":false,"bench":false}
```

### IMG_BEGIN

```json
{"id":7,"len":6809,"w":320,"h":240,"seq":3}
```

主机按 `len` 收满分片后拼成 JPEG；`id` 用于丢弃过期帧。

### AUDIO_BEGIN

```json
{"len":24752,"samples":48000,"codec":"adpcm","block":132,
 "rate":16000,"ch":1,"bits":16,"seq":5}
```

- `codec`：`adpcm`（IMA，4:1）或 `pcm`（兼容旧固件）。
- ADPCM 块：`int16 pred(LE) + uint8 index + uint8 保留 + 4bit nibble`，每块 **256 采样 / 132 字节**；`samples` 是解码后总采样数。
- 主机按 `len` 收满后解码成 int16 PCM，再加 44 字节 WAV 头即可播放/下载。
- 录音期间设备会停止推流，避免串口带宽争用。

## 4. 时序

单张拍照：

```
主机  CMD  {"cmd":"capture"}  seq=3
设备  ACK  {"seq":3,"ok":1}
设备  IMG_BEGIN {"id":7,"len":6809,...}
设备  IMG_CHUNK × 7（最后一帧 681 B）
```

实时画面：

```
主机  CMD  {"cmd":"stream","on":1,"fps":2}   seq=4
设备  ACK  {"seq":4,"ok":1}
设备  IMG_BEGIN / IMG_CHUNK ...（循环，seq=4）
设备  STATUS（每 2 s，seq=0）
主机  CMD  {"cmd":"stream","on":0}           seq=5
设备  ACK  {"seq":5,"ok":1}
```

## 5. 约束与已知取舍

- `IMG_CHUNK` 固定 1024 B，最后一帧可短；BLE 阶段改为 MTU-3（约 244 B）。
- 固件发送帧期间丢弃日志，避免日志文本插进帧中间；接收端仍能靠 MAGIC + CRC 重新同步。
- 921600 下 3.6–9 KB 一帧约 0.04–0.08 s，实时画面 6 fps；音频 ADPCM 4:1 可与图像同时传输。
- 不传 base64、不传 LOG/CONFIG/PING 帧、无 IMG_END（长度已知）。
