
import socket
import struct
import time
import threading

import cv2
import numpy as np

from zeroconf import Zeroconf, ServiceBrowser, ServiceListener

# =====================================
# SENSOR CONFIGURATION
# =====================================

WIDTH = 32
HEIGHT = 24
PIXELS = WIDTH * HEIGHT

HEADER_SIZE = 8
FRAME_SIZE = PIXELS * 4

MAGIC = b"THRM"

# =====================================
# DISPLAY CONFIGURATION
# =====================================

DISPLAY_WIDTH = 800
DISPLAY_HEIGHT = 600

TEMP_MIN = 15.0
TEMP_MAX = 45.0

# =====================================
# ESP32 DISCOVERY
# =====================================

SERVICE_TYPE = "_thermal._tcp.local."

discovered_devices = {}
device_lock = threading.Lock()


class ThermalListener(ServiceListener):

    def add_service(self, zeroconf, service_type, name):

        info = zeroconf.get_service_info(
            service_type,
            name
        )

        if info is None:
            return

        addresses = info.parsed_addresses()

        if not addresses:
            return

        ip = addresses[0]
        port = info.port

        with device_lock:

            discovered_devices[name] = (
                ip,
                port
            )

        print(
            f"Thermal ESP32 discovered: {ip}:{port}"
        )

    def update_service(self, zeroconf, service_type, name):

        self.add_service(
            zeroconf,
            service_type,
            name
        )

    def remove_service(self, zeroconf, service_type, name):

        with device_lock:

            discovered_devices.pop(
                name,
                None
            )

        print("Thermal ESP32 removed:", name)


def get_device():

    with device_lock:

        if discovered_devices:

            return next(
                iter(discovered_devices.values())
            )

    return None


# =====================================
# RECEIVE EXACT NUMBER OF BYTES
# =====================================

def receive_exact(sock, size):

    data = bytearray()

    while len(data) < size:

        chunk = sock.recv(
            size - len(data)
        )

        if not chunk:

            raise ConnectionError(
                "ESP32 disconnected"
            )

        data.extend(chunk)

    return bytes(data)


# =====================================
# CONNECT TO ESP32
# =====================================

def connect_esp32():

    while True:

        device = get_device()

        if device is None:

            print("Searching for ESP32...")

            time.sleep(1)

            continue

        ip, port = device

        sock = socket.socket(
            socket.AF_INET,
            socket.SOCK_STREAM
        )

        sock.settimeout(5)

        try:

            print(
                f"Connecting to ESP32 at {ip}:{port}"
            )

            sock.connect(
                (ip, port)
            )

            sock.settimeout(None)

            print("Connected successfully!")

            return sock

        except OSError as error:

            print("Connection failed:", error)

            sock.close()

            time.sleep(2)


# =====================================
# PROCESS THERMAL FRAME
# =====================================

def process_frame(temperatures):

    frame = temperatures.reshape(
        HEIGHT,
        WIDTH
    )

    minimum = float(frame.min())
    maximum = float(frame.max())

    center = float(frame[12, 16])

    # Fixed temperature normalization
    normalized = (
        (frame - TEMP_MIN) /
        max(TEMP_MAX - TEMP_MIN, 0.1)
    )

    normalized = np.clip(
        normalized,
        0,
        1
    )

    gray = (
        normalized * 255
    ).astype(np.uint8)

    # Inferno color map
    thermal = cv2.applyColorMap(
        gray,
        cv2.COLORMAP_INFERNO
    )

    # Smooth enlargement
    thermal = cv2.resize(
        thermal,
        (DISPLAY_WIDTH, DISPLAY_HEIGHT),
        interpolation=cv2.INTER_CUBIC
    )

    return (
        thermal,
        minimum,
        maximum,
        center
    )


# =====================================
# MAIN APPLICATION
# =====================================

def main():

    print("==============================")
    print("MLX90640 THERMAL CAMERA")
    print("==============================")

    # Start mDNS discovery
    zeroconf = Zeroconf()

    listener = ThermalListener()

    browser = ServiceBrowser(
        zeroconf,
        SERVICE_TYPE,
        listener
    )

    sock = None

    previous_time = time.perf_counter()

    fps = 0.0

    try:

        while True:

            if sock is None:

                sock = connect_esp32()

            try:

                # Read packet header
                header = receive_exact(
                    sock,
                    HEADER_SIZE
                )

                magic, frame_number = struct.unpack(
                    "<4sI",
                    header
                )

                if magic != MAGIC:

                    raise ValueError(
                        "Invalid frame header"
                    )

                # Read 768 float32 values
                raw_data = receive_exact(
                    sock,
                    FRAME_SIZE
                )

                temperatures = np.frombuffer(
                    raw_data,
                    dtype="<f4"
                ).copy()

                if not np.isfinite(temperatures).all():

                    print("Invalid temperature frame")

                    continue

                # Process image
                (
                    thermal,
                    minimum,
                    maximum,
                    center
                ) = process_frame(temperatures)

                # Calculate FPS
                current_time = time.perf_counter()

                elapsed = current_time - previous_time

                if elapsed > 0:

                    fps = 1.0 / elapsed

                previous_time = current_time

                # Add information
                cv2.putText(
                    thermal,
                    f"MIN: {minimum:.1f} C",
                    (15, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2
                )

                cv2.putText(
                    thermal,
                    f"MAX: {maximum:.1f} C",
                    (15, 60),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2
                )

                cv2.putText(
                    thermal,
                    f"CENTER: {center:.1f} C",
                    (15, 90),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2
                )

                cv2.putText(
                    thermal,
                    f"FPS: {fps:.1f}",
                    (15, 120),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2
                )

                cv2.putText(
                    thermal,
                    f"FRAME: {frame_number}",
                    (15, 150),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2
                )

                # Show thermal camera
                cv2.imshow(
                    "ESP32 MLX90640 Thermal Camera",
                    thermal
                )

                if frame_number % 10 == 0:

                    print(
                        f"Frame {frame_number} | "
                        f"Min {minimum:.1f} C | "
                        f"Max {maximum:.1f} C | "
                        f"FPS {fps:.2f}"
                    )

                key = cv2.waitKey(1) & 0xFF

                if key == ord("q") or key == 27:

                    break

            except (OSError, ConnectionError, ValueError) as error:

                print("Stream error:", error)

                if sock:
                    sock.close()

                sock = None

                time.sleep(1)

    except KeyboardInterrupt:

        print("Stopping...")

    finally:

        if sock:
            sock.close()

        browser.cancel()

        zeroconf.close()

        cv2.destroyAllWindows()

        print("Thermal camera stopped.")


if __name__ == "__main__":

    main()
