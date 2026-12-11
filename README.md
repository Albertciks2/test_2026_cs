# test_2026_cs
================================================================================
CONTAINERIZED CPU TEMPERATURE COLLECTION SYSTEM
Implementation & Reproduction Tutorial
================================================================================

OVERVIEW
--------------------------------------------------------------------------------
This tutorial explains how to build and run a containerized data collection
pipeline using Docker Compose, Python, Mosquitto MQTT, and MySQL. The system
collects CPU temperature measurements from a configured classroom virtual
machine (VM), publishes the readings as JSON messages to an existing Mosquitto
broker, and persists them into an existing MySQL database.

Virtual machines typically do not expose physical CPU hardware sensors
(/sys/class/thermal). To handle this reliably in a lab environment, the
publisher container optionally connects to the remote VM over SSH to verify the
host and check for a thermal sensor, automatically falling back to generating
realistic simulated CPU temperatures (gradually drifting between 38.0 C and
82.0 C) when hardware sensors are unavailable.


SYSTEM ARCHITECTURE
--------------------------------------------------------------------------------
1. VirtualBox Ubuntu VM (Host / Target Node)
   - Runs Ubuntu (64-bit) with Bridged Networking so it receives a dedicated
     LAN IP address reachable by the classroom network, Mosquitto, and MySQL.

2. cpu_temp_publisher (Docker Container - Python 3.11)
   - Role: Connects to the classroom VM over SSH (optional), reads or simulates
     CPU temperature every 5 seconds, and publishes JSON payloads.
   - Connection: Connects to Mosquitto via TCP (default port 1883) and publishes
     to topic 'sensors/cpu/temp' using QoS 1.

3. Mosquitto Broker (Existing Host/Network Service)
   - Role: Routes incoming temperature messages from publishers to subscribed
     consumers.
   - Connection: Listens on port 1883 (configurable via .env).

4. cpu_temp_subscriber (Docker Container - Python 3.11)
   - Role: Subscribes to the MQTT topic, parses JSON payloads, and inserts
     records into MySQL.
   - Connection: Connects to Mosquitto (port 1883) and MySQL (port 3306 or
     custom port).

5. MySQL Server (Existing Host/Network Service)
   - Role: Stores historical CPU temperature measurements, host identifiers, and
     timestamps.
   - Connection: Listens on port 3306 (or custom port such as 3307).


PREREQUISITES
--------------------------------------------------------------------------------
Before starting, ensure the following components are available:
- Oracle VM VirtualBox installed on the host computer.
- An Ubuntu Server or Desktop 64-bit ISO installation image downloaded.
- An existing Mosquitto MQTT broker reachable on the network (note its IP
  address, port, and username/password if anonymous access is disabled).
- An existing MySQL server reachable on the network (note its IP address,
  port, and credentials with privileges to create tables and insert rows).


STEP 0: CREATE THE VIRTUALBOX VM AND INSTALL UBUNTU
--------------------------------------------------------------------------------
1. Create the Virtual Machine in VirtualBox:
   Open Oracle VM VirtualBox, click 'New', and configure the General settings:
   - VM Name: alberts_cupriks (or your assigned classroom VM name)
   - OS: Linux
   - OS Distribution: Ubuntu
   - OS Version: Ubuntu (64-bit)

2. Configure Hardware and Display Settings:
   Open the VM 'Settings' and set the following resources:
   - System -> Motherboard:
     * Base Memory: 8192 MB (8 GB)
   - System -> Processor:
     * Number of CPUs: 8 CPUs
     * Processing Cap: 100%
   - Display -> Screen:
     * Video Memory: 128 MB
     * Number of Virtual Monitors: 1
     * Scale Factor: 100% (All Monitors)
   - Storage:
     * Create a virtual hard disk (at least 25 GB VDI, dynamically allocated).
     * Attach your downloaded Ubuntu (64-bit) ISO image to the virtual
       optical drive.

3. Configure Network Adapter (Critical for Classroom Connectivity):
   - Go to Settings -> Network -> Adapter 1:
     * Check 'Enable Network Adapter'.
     * Attached to: Bridged Adapter (select your active physical network
       interface).
   Note: Bridged Adapter places the VM directly on the classroom local network
   so it can communicate with the external Mosquitto broker, MySQL server, and
   SSH connections.

4. Install Ubuntu and Prepare System Packages:
   - Start the VM and follow the Ubuntu installer prompts:
     * Select your language and keyboard layout.
     * Create your user account and password (e.g., user 'test2').
     * Enable 'Install OpenSSH server' during setup (or install it after boot).
     * Complete installation, remove the installation ISO when prompted, and
       reboot into Ubuntu.
   - Log into the Ubuntu terminal, check your assigned Bridged IP address, and
     install SSH, Docker Engine, and Docker Compose:

       hostname -I
       sudo apt update && sudo apt upgrade -y
       sudo apt install -y openssh-server ca-certificates curl gnupg
       sudo systemctl enable --now ssh

   - Install Docker Engine and the Docker Compose plugin following the official
     Docker apt repository setup, then verify:

       sudo docker compose version

Verification:
Run 'hostname -I' to note the VM's LAN IP address, and confirm 'sudo systemctl
status ssh' shows active (running).


STEP 1: PREPARE THE MYSQL DATABASE AND TABLE
--------------------------------------------------------------------------------
Connect to your MySQL server (using MySQL Workbench or the mysql CLI) and
execute the following SQL statements to create the target database, table, and
dedicated application user:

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

Verification:
Run 'DESCRIBE cpu_monitoring.cpu_temperatures;' and confirm the five columns
(id, vm_host, temperature_c, recorded_at, created_at) exist.


STEP 2: CREATE THE PROJECT DIRECTORY STRUCTURE
--------------------------------------------------------------------------------
Create a project directory named 'cpu-collector' with separate subdirectories
for the 'publisher' and 'subscriber' services:

    cpu-collector/
    |-- .env
    |-- .gitignore
    |-- docker-compose.yml
    |-- publisher/
    |   |-- Dockerfile
    |   |-- requirements.txt
    |   `-- publisher.py
    `-- subscriber/
        |-- Dockerfile
        |-- requirements.txt
        `-- subscriber.py

Run the following commands in your terminal to initialize the folders:

    mkdir -p ~/cpu-collector/publisher ~/cpu-collector/subscriber
    cd ~/cpu-collector

Verification:
Run 'ls -la ~/cpu-collector' and confirm both 'publisher' and 'subscriber'
directories are present.


STEP 3: CONFIGURE ENVIRONMENT VARIABLES AND DOCKER COMPOSE
--------------------------------------------------------------------------------
1. Create the '.env' file inside '~/cpu-collector' ('nano .env') and populate
   it with your environment-specific values:

    # Classroom Remote VM Credentials
    VM_IP=192.168.1.50
    VM_USER=test2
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

Configuration Notes:
- Set USE_SSH=true to connect to the remote classroom VM using VM_IP, VM_USER,
  and VM_PASSWORD. Set USE_SSH=false to generate simulated readings locally
  without attempting an SSH login.
- Leave MQTT_USER and MQTT_PASSWORD blank if your Mosquitto broker allows
  anonymous connections.
- Avoid committing .env to Git repositories so credentials remain private.
  Create a .gitignore file with:

    echo ".env" > .gitignore

2. Create 'docker-compose.yml' inside '~/cpu-collector' ('nano docker-compose.yml'):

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

Networking Note:
Using 'network_mode: host' on Linux allows both containers to reach local
Mosquitto and MySQL services bound to 127.0.0.1 or LAN interfaces directly. On
macOS or Windows Docker Desktop, remove 'network_mode: host' and set MQTT_HOST
and MYSQL_HOST to 'host.docker.internal' (or the remote server's IP address).

Verification:
Run 'ls -la ~/cpu-collector' and verify that .env, .gitignore, and
docker-compose.yml exist.


STEP 4: IMPLEMENT THE PUBLISHER SERVICE
--------------------------------------------------------------------------------
Move into the publisher directory:

    cd ~/cpu-collector/publisher

1. Create 'publisher/requirements.txt' ('nano requirements.txt'):

    paho-mqtt==2.1.0
    paramiko==3.5.0

2. Create 'publisher/Dockerfile' ('nano Dockerfile'):

    FROM python:3.11-slim

    WORKDIR /app
    COPY requirements.txt .
    RUN pip install --no-cache-dir -r requirements.txt

    COPY publisher.py .

    CMD ["python", "-u", "publisher.py"]

3. Create 'publisher/publisher.py' ('nano publisher.py'):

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

Verification:
Run 'ls -la ~/cpu-collector/publisher' and confirm Dockerfile, requirements.txt,
and publisher.py are present.


STEP 5: IMPLEMENT THE SUBSCRIBER SERVICE
--------------------------------------------------------------------------------
Move into the subscriber directory:

    cd ~/cpu-collector/subscriber

1. Create 'subscriber/requirements.txt' ('nano requirements.txt'):

    paho-mqtt==2.1.0
    mysql-connector-python==9.1.0

2. Create 'subscriber/Dockerfile' ('nano Dockerfile'):

    FROM python:3.11-slim

    WORKDIR /app
    COPY requirements.txt .
    RUN pip install --no-cache-dir -r requirements.txt

    COPY subscriber.py .

    CMD ["python", "-u", "subscriber.py"]

3. Create 'subscriber/subscriber.py' ('nano subscriber.py'):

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

Verification:
Run 'ls -la ~/cpu-collector/subscriber' and confirm Dockerfile, requirements.txt,
and subscriber.py are present.


STEP 6: BUILD, RUN, AND VERIFY THE PIPELINE
--------------------------------------------------------------------------------
1. Build the Docker images and start both containers in detached mode
   (prepend 'sudo' if your Linux user is not in the docker group):

    cd ~/cpu-collector
    sudo docker compose up -d --build

   Verification:
   Run 'sudo docker compose ps' and confirm both 'cpu_temp_publisher' and
   'cpu_temp_subscriber' display a status of 'Up'.

2. Monitor live message publishing and database inserts:

    sudo docker compose logs -f

   Verification:
   Every 5 seconds, cpu_temp_publisher prints a 'Published: {...}' line,
   immediately followed by cpu_temp_subscriber printing 'Saved to MySQL: {...}'.
   Press Ctrl + C to exit the log stream while leaving the containers running.

3. Query the MySQL database to confirm persistence (works even if the mysql
   CLI client is not installed on the host VM):

    sudo docker exec cpu_temp_subscriber python -c "import os, mysql.connector; c=mysql.connector.connect(host=os.getenv('MYSQL_HOST'), port=int(os.getenv('MYSQL_PORT',3306)), database=os.getenv('MYSQL_DATABASE'), user=os.getenv('MYSQL_USER'), password=os.getenv('MYSQL_PASSWORD')); cur=c.cursor(); cur.execute('SELECT * FROM cpu_temperatures ORDER BY id DESC LIMIT 5'); print('\n'.join(str(r) for r in cur.fetchall()))"

   Verification:
   Five rows print to the terminal, showing auto-incremented IDs, the VM host
   identifier, decimal temperature readings, and UTC timestamps.


TROUBLESHOOTING
--------------------------------------------------------------------------------
- 'Unknown database' error in subscriber logs:
  Verify that MYSQL_DATABASE in .env matches the actual schema name created in
  MySQL (rather than a username such as 'root'). After editing .env, apply
  changes with:
      sudo docker compose up -d --force-recreate

- 'Connection refused' to MySQL or Mosquitto:
  Confirm both services are running ('sudo systemctl status mosquitto mysql')
  and check which ports they bind to ('sudo ss -tlnp'). Ensure MQTT_PORT and
  MYSQL_PORT in .env match those listening ports.

- Stopping or restarting the pipeline:
  Run 'sudo docker compose down' to stop and remove the containers, or
  'sudo docker compose restart' to restart them. Existing rows in your external
  MySQL database remain intact.
