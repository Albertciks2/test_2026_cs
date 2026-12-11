# test_2026_cs

cat << 'EOF' > ~/mosquitto/cpu-collector/README.md
# Containerized CPU Temperature Collection System

This guide explains how to deploy and run a containerized data collection pipeline using **Docker Compose**, **Python**, **Mosquitto MQTT**, and **MySQL**. The system collects CPU temperature measurements from a configured classroom virtual machine (VM), publishes the readings as JSON messages to an existing Mosquitto broker, and stores them in an existing MySQL database.

Virtual machines typically do not expose physical CPU thermal sensors (`/sys/class/thermal`). To handle this in a lab environment, the publisher container optionally connects to the remote VM over SSH to verify the host and check for a thermal sensor, automatically falling back to generating realistic simulated CPU temperatures (gradually drifting between `38.0°C` and `82.0°C`) when no hardware sensor is present.

---

## System Architecture

| Component | Type | Role | Connection & Protocol Details |
| :--- | :--- | :--- | :--- |
| **`cpu_temp_publisher`** | Docker Container (Python 3.11) | Connects to the classroom VM over SSH (optional), reads or simulates CPU temperature every 5 seconds, and publishes JSON payloads | Connects to Mosquitto via TCP (`1883`) and publishes to topic `sensors/cpu/temp` (QoS 1) |
| **Mosquitto Broker** | Existing Host/Network Service | Routes incoming temperature messages from publishers to subscribed consumers | Listens on port `1883` (configurable via `.env`) |
| **`cpu_temp_subscriber`** | Docker Container (Python 3.11) | Subscribes to the MQTT topic, parses JSON payloads, and inserts records into MySQL | Connects to Mosquitto (`1883`) and MySQL (`3306` or custom port) |
| **MySQL Server** | Existing Host/Network Service | Stores historical CPU temperature measurements, host identifiers, and timestamps | Listens on port `3306` (or custom port such as `3307`) |

---

## Prerequisites

* **Linux host or VM** with **Docker Engine** and the **Docker Compose** plugin (`docker compose version`) installed.
* **Existing Mosquitto MQTT broker** reachable from the Docker host.
* **Existing MySQL server** reachable from the Docker host.
* **Classroom remote VM credentials:** IP address, SSH username, and password.

---

## Step 1: Prepare the MySQL Database and Table

Connect to your MySQL server and execute the following SQL statements to create the database, table, and user:

```sql
CREATE DATABASE IF NOT EXISTS cpu_monitoring;
USE cpu_monitoring;

CREATE TABLE IF NOT EXISTS cpu_temperatures (
    id INT AUTO_INCREMENT PRIMARY KEY,
    vm_host VARCHAR(100) NOT NULL,
    temperature_c DECIMAL(5, 2) NOT NULL,
    recorded_at DATETIME NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Optional: Create a dedicated user instead of using root
CREATE USER IF NOT EXISTS 'mqtt_user'@'%' IDENTIFIED BY 'StrongPassword123!';
GRANT SELECT, INSERT ON cpu_monitoring.* TO 'mqtt_user'@'%';
FLUSH PRIVILEGES;
```

---

## Step 2: Create the Project Directory Structure

```text
cpu-collector/
├── .env
├── .gitignore
├── docker-compose.yml
├── publisher/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── publisher.py
└── subscriber/
    ├── Dockerfile
    ├── requirements.txt
    └── subscriber.py
```

```bash
mkdir -p ~/cpu-collector/publisher ~/cpu-collector/subscriber
cd ~/cpu-collector
```

---

## Step 3: Configure Environment Variables and Docker Compose

### 1. `.env`

Create `.env` inside `~/cpu-collector` with your environment-specific values (add `.env` to `.gitignore` so credentials are never committed to Git):

```ini
# Classroom Remote VM Credentials
VM_IP=192.168.1.50
VM_USER=student
VM_PASSWORD=classroom_password
USE_SSH=true

# Existing Mosquitto MQTT Broker
MQTT_HOST=127.0.0.1
MQTT_PORT=1883
MQTT_TOPIC=sensors/cpu/temp
MQTT_USER=
MQTT_PASSWORD=

# Existing MySQL Database
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=cpu_monitoring
MYSQL_USER=mqtt_user
MYSQL_PASSWORD=StrongPassword123!

# Data Collection Interval (seconds)
PUBLISH_INTERVAL=5
```

### 2. `docker-compose.yml`

```yaml
services:
  publisher:
    build: ./publisher
    container_name: cpu_temp_publisher
    env_file:
      - .env
    network_mode: host
    restart: unless-stopped

  subscriber:
    build: ./subscriber
    container_name: cpu_temp_subscriber
    env_file:
      - .env
    network_mode: host
    restart: unless-stopped
```

> **Networking Note:** Using `network_mode: host` on Linux lets both containers reach local Mosquitto and MySQL services directly. On macOS or Windows Docker Desktop, remove `network_mode: host` and set `MQTT_HOST` and `MYSQL_HOST` to `host.docker.internal` (or the remote server IP).

---

## Step 4: Implement the Publisher Service

### 1. `publisher/requirements.txt`

```text
paho-mqtt==2.1.0
paramiko==3.5.0
```

### 2. `publisher/Dockerfile`

```dockerfile
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY publisher.py .

CMD ["python", "-u", "publisher.py"]
```

### 3. `publisher/publisher.py`

```python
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
    """Generate a realistic CPU temperature with gradual random drift."""
    global current_sim_temp
    drift = random.uniform(-1.5, 1.5)
    current_sim_temp = max(38.0, min(82.0, current_sim_temp + drift))
    return round(current_sim_temp, 2)


def read_remote_or_generate_temp() -> tuple[str, float]:
    """Connect to the classroom VM over SSH; fall back to simulated temperature."""
    if not USE_SSH:
        return VM_IP, generate_temperature()

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        ssh.connect(VM_IP, username=VM_USER, password=VM_PASSWORD, timeout=5)
        _, stdout, _ = ssh.exec_command(
            "hostname && cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null"
        )
        lines = stdout.read().decode().strip().splitlines()
        host_label = lines[0] if lines else VM_IP
        if len(lines) >= 2 and lines[1].isdigit():
            temp_c = round(int(lines[1]) / 1000.0, 2)
            return host_label, temp_c
        return host_label, generate_temperature()
    except Exception as exc:
        print(f"SSH notice ({exc}); generating simulated temperature for {VM_IP}")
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
```

---

## Step 5: Implement the Subscriber Service

### 1. `subscriber/requirements.txt`

```text
paho-mqtt==2.1.0
mysql-connector-python==9.1.0
```

### 2. `subscriber/Dockerfile`

```dockerfile
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY subscriber.py .

CMD ["python", "-u", "subscriber.py"]
```

### 3. `subscriber/subscriber.py`

```python
import json
import os
import time

import mysql.connector
import paho.mqtt.client as mqtt

MQTT_HOST = os.getenv("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "sensors/
