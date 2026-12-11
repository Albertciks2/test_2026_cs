import json
import os
import random
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import paramiko

VM_IP = os.getenv("VM_IP", "127.0.0.1")
VM_USER = os.getenv("VM_USER", "")
VM_PASSWORD = os.getenv("VM_PASSWORD", "")
USE_SSH = os.getenv("USE_SSH", "false").lower() == "true"

MQTT_HOST = os.getenv("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "sensors/cpu/temp")
MQTT_USER = os.getenv("MQTT_USER", "")
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD", "")
PUBLISH_INTERVAL = int(os.getenv("PUBLISH_INTERVAL", "5"))

current_sim_temp = 52.0


def generate_temperature() -> float:
    """Generate a realistic CPU temperature with gradual drift."""
    global current_sim_temp
    drift = random.uniform(-1.5, 1.5)
    current_sim_temp = max(38.0, min(82.0, current_sim_temp + drift))
    return round(current_sim_temp, 2)


def read_remote_or_generate_temp() -> tuple[str, float]:
    """Optionally SSH into the classroom VM; fall back to generated temp."""
    if not USE_SSH:
        return VM_IP, generate_temperature()

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        ssh.connect(VM_IP, username=VM_USER, password=VM_PASSWORD, timeout=5)
        _, stdout, _ = ssh.exec_command("hostname && cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null")
        lines = stdout.read().decode().strip().splitlines()
        host_label = lines[0] if lines else VM_IP
        if len(lines) >= 2 and lines[1].isdigit():
            temp_c = round(int(lines[1]) / 1000.0, 2)
            return host_label, temp_c
        return host_label, generate_temperature()
    except Exception as exc:
        print(f"SSH warning ({exc}); using simulated reading for {VM_IP}")
        return VM_IP, generate_temperature()
    finally:
        ssh.close()


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASSWORD)

    client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()
    print(f"Publisher connected to {MQTT_HOST}:{MQTT_PORT}, topic '{MQTT_TOPIC}'")

    while True:
        host_label, temp_c = read_remote_or_generate_temp()
        payload = {
            "vm_host": host_label,
            "temperature_c": temp_c,
            "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        }
        result = client.publish(MQTT_TOPIC, json.dumps(payload), qos=1)
        result.wait_for_publish()
        print(f"Published: {payload}")
        time.sleep(PUBLISH_INTERVAL)


if __name__ == "__main__":
    main()
