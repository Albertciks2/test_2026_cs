import json
import os
import time

import mysql.connector
import paho.mqtt.client as mqtt

MQTT_HOST = os.getenv("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "sensors/cpu/temp")
MQTT_USER = os.getenv("MQTT_USER", "")
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD", "")

MYSQL_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "database": os.getenv("MYSQL_DATABASE", "cpu_monitoring"),
    "user": os.getenv("MYSQL_USER", "mqtt_user"),
    "password": os.getenv("MYSQL_PASSWORD", ""),
}

db_conn = None


def get_db_connection():
    global db_conn
    if db_conn is None or not db_conn.is_connected():
        db_conn = mysql.connector.connect(**MYSQL_CONFIG)
    else:
        db_conn.ping(reconnect=True, attempts=3, delay=2)
    return db_conn


def save_reading(vm_host: str, temperature_c: float, recorded_at: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    query = (
        "INSERT INTO cpu_temperatures (vm_host, temperature_c, recorded_at) "
        "VALUES (%s, %s, %s)"
    )
    cursor.execute(query, (vm_host, temperature_c, recorded_at))
    conn.commit()
    cursor.close()


def on_connect(client, userdata, flags, reason_code, properties):
    print(f"Subscriber connected with code: {reason_code}")
    client.subscribe(MQTT_TOPIC, qos=1)
    print(f"Subscribed to '{MQTT_TOPIC}'")


def on_message(client, userdata, msg):
    try:
        data = json.loads(msg.payload.decode("utf-8"))
        save_reading(data["vm_host"], float(data["temperature_c"]), data["recorded_at"])
        print(f"Saved to MySQL: {data}")
    except Exception as exc:
        print(f"Error processing message: {exc}")


def main():
    while True:
        try:
            get_db_connection()
            print("MySQL connection verified.")
            break
        except Exception as exc:
            print(f"Waiting for MySQL ({exc})...")
            time.sleep(3)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if MQTT_USER:
        client.username_pw_set(MQTT_USER, MQTT_PASSWORD)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_forever()


if __name__ == "__main__":
    main()

