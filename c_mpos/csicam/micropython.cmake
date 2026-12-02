# MicroPython USER_C_MODULE: MIPI-CSI camera (csicam) for the ESP32-P4,
# built on Espressif's esp_video component (V4L2 devices, ISP, sensor
# auto-detect). build_mpos.sh adds esp_video to the port's idf_component.yml
# and passes this file for the esp32p4 target only:
#   USER_C_MODULE=<repo>/c_mpos/csicam/micropython.cmake

add_library(usermod_csicam INTERFACE)

target_sources(usermod_csicam INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}/csicam_hw.c
    ${CMAKE_CURRENT_LIST_DIR}/csicam_jpeg.c
    ${CMAKE_CURRENT_LIST_DIR}/csicam_worker.c
    ${CMAKE_CURRENT_LIST_DIR}/modcsicam.c
)

target_include_directories(usermod_csicam INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}
    # The hardware JPEG encoder (csicam_jpeg.c). main does not list
    # esp_driver_jpeg among its requirements; the library itself is linked
    # because esp_video already requires it.
    ${IDF_PATH}/components/esp_driver_jpeg/include
)

# The sensor is controlled over the I2C bus that machine.I2C already drives
# (touch and audio are on it too), through ESP-IDF's i2c_master driver
# (esp_sccb_intf). So machine.I2C must be built on i2c_master as well:
# MicroPython's esp32 port uses the legacy I2C driver unless
# MICROPY_HW_ESP_NEW_I2C_DRIVER is set. usermod's definitions reach the whole
# port, including machine_i2c.c.
target_compile_definitions(usermod_csicam INTERFACE MICROPY_HW_ESP_NEW_I2C_DRIVER=1)

target_link_libraries(usermod INTERFACE usermod_csicam)
