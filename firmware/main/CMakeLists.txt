idf_component_register(SRCS "main.c" "bench_jpeg.c"
                       INCLUDE_DIRS "."
                       REQUIRES dc_board dc_proto dc_link dc_cam dc_lcd dc_mic json esp_timer)
