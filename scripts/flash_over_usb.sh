mydir=$(readlink -f "$0")
mydir=$(dirname "$mydir")
fwfile="$0"
# This would break the --erase-all
#if [ -z "$fwfile" ]; then
fwfile="$mydir/../lvgl_micropython/build/lvgl_micropy_ESP32_GENERIC_S3-SPIRAM_OCT-16.bin"
#fi
# ./scripts/flash_over_usb.sh esp32s3-quad: the image for boards with quad PSRAM
if [ "$1" == "esp32s3-quad" ]; then
    fwfile="$mydir/../lvgl_micropython/build/lvgl_micropy_ESP32_GENERIC_S3-16.bin"
    shift
fi
ls -al $fwfile
echo "Add --erase-all if needed"
sleep 5
# This needs python and the esptool
python=$(ls -tr ~/.espressif/python_env/*/bin/python|tail -1)
$python -m esptool --chip esp32s3 --before default_reset --after hard_reset write_flash --flash_mode dio --flash_size 16MB --flash_freq 80m 0 $fwfile $@

