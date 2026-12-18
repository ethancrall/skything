#!/bin/sh
# Reset the Car Thing's Bluetooth chip, then attach it to the kernel as hci0.
# GPIO number and serial port as used by llizardOS on the same hardware.
PIN=493
[ -d /sys/class/gpio/gpio$PIN ] || echo $PIN > /sys/class/gpio/export
echo out > /sys/class/gpio/gpio$PIN/direction
echo 0 > /sys/class/gpio/gpio$PIN/value
sleep 1
echo 1 > /sys/class/gpio/gpio$PIN/value
sleep 1
exec btattach -P bcm -B /dev/ttyS1
