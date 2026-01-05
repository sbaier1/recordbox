#!/usr/bin/env python3
import RPi.GPIO as GPIO
import subprocess
import threading
import time
import atexit
import sys
import os
import signal
import glob

# === GPIO Pins ===
BUTTON_PIN = 10
LED_PIN = 27

# === Recording params ===
NUM_CHANNELS = 18
SAMPLE_RATE = 44100
BIT_DEPTH = 24
LONG_PRESS_DURATION = 3.0  # seconds

# === File paths ===
RECORDING_DIR = os.getenv("RECORDING_DIR", os.path.join(os.path.expanduser("~"), "recordings"))
if not os.path.exists(RECORDING_DIR):
    os.makedirs(RECORDING_DIR)

# Directory for individual channel FLAC files
def get_channel_dir(timestamp):
    channel_dir = os.path.join(RECORDING_DIR, f"multitrack_{timestamp}")
    if not os.path.exists(channel_dir):
        os.makedirs(channel_dir)
    return channel_dir

# === Globals ===
recording = False
processes = {}
lock = threading.Lock()

def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)

# Clean up GPIO on exit
def cleanup_gpio():
    GPIO.output(LED_PIN, GPIO.LOW)
    GPIO.cleanup()

atexit.register(cleanup_gpio)

def start_multichannel_recording():
    """Start recording 18 separate channels as individual FLAC files."""
    global processes

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    channel_dir = get_channel_dir(timestamp)
    log(f"Starting multichannel recording to directory: {channel_dir}")

    # Build arecord|ffmpeg command
    arecord_cmd = [
        "arecord",
        "-D", "hw:XR18",
        "-f", "S24_3LE",
        "-c", str(NUM_CHANNELS),
        "-r", str(SAMPLE_RATE),
        "-t", "raw"
    ]

    ffmpeg_cmd = [
        "ffmpeg",
        "-f", "s24le",
        "-ar", str(SAMPLE_RATE),
        "-ac", str(NUM_CHANNELS),
        "-i", "-"
    ]

    # Output FLACs for each channel
    for channel in range(NUM_CHANNELS):
        ch_flac = os.path.join(channel_dir, f"channel_{channel+1:02d}.flac")
        ffmpeg_cmd += ["-map_channel", f"0.0.{channel}", ch_flac]

    # Output stereo mix as MP3 (channels 16 and 17, i.e. 0-indexed 15 and 16)
    stereo_mp3 = os.path.join(channel_dir, f"stereo_mix_{timestamp}.mp3")
    ffmpeg_cmd += [
       "-filter_complex", "pan=stereo|c0=c16|c1=c17,loudnorm=I=-12:TP=-1.5:LRA=11[aout]",
       "-map", "[aout]", # If your filter chain ends with [aout], ensure it's named: ...LRA=11[aout]
       "-c:a", "libmp3lame",
       "-q:a", "0",
       stereo_mp3
    ]

    log(f"Running: {' '.join(arecord_cmd)} | {' '.join(ffmpeg_cmd)}")
    try:
        arecord_proc = subprocess.Popen(arecord_cmd, stdout=subprocess.PIPE)
        ffmpeg_proc = subprocess.Popen(ffmpeg_cmd, stdin=arecord_proc.stdout)
        processes['main_proc'] = ffmpeg_proc
        processes['arecord_proc'] = arecord_proc
        processes['timestamp'] = timestamp
        GPIO.output(LED_PIN, GPIO.HIGH)
        return channel_dir
    except Exception as e:
        log(f"Error starting multichannel recording: {e}")
        GPIO.output(LED_PIN, GPIO.LOW)
        return None

def stop_multichannel_recording():
    global processes
    arecord_proc = processes.get('arecord_proc')
    main_proc = processes.get('main_proc')
    if main_proc or arecord_proc:
        log("Stopping multichannel recording")
        if arecord_proc:
            try:
                arecord_proc.terminate()
                arecord_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                arecord_proc.kill()
            except Exception as e:
                log(f"Error stopping arecord process: {e}")
        if main_proc:
            try:
                main_proc.terminate()
                main_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                main_proc.kill()
            except Exception as e:
                log(f"Error stopping ffmpeg process: {e}")
        GPIO.output(LED_PIN, GPIO.LOW)
        processes.pop('arecord_proc', None)
        processes.pop('main_proc', None)
        processes.pop('timestamp', None)



# Function to create a directory listing for all recorded FLAC files
def create_directory_listing(channel_dir):
    """
    Create a text file with a listing of all recorded FLAC files.
    """
    timestamp = os.path.basename(channel_dir).replace("multitrack_", "")
    listing_file = os.path.join(channel_dir, "channel_list.txt")
    
    try:
        with open(listing_file, "w") as f:
            # Write header
            f.write("Channel recordings for session: {}\n".format(timestamp))
            f.write("=" * 50 + "\n\n")
            
            # List all FLAC files in the directory
            flac_files = sorted(glob.glob(os.path.join(channel_dir, "*.flac")))
            for i, flac_file in enumerate(flac_files):
                file_size = os.path.getsize(flac_file) / (1024 * 1024)  # Size in MB
                f.write(f"{i+1:02d}: {os.path.basename(flac_file)} ({file_size:.2f} MB)\n")
                
        log(f"Created channel listing file: {listing_file}")
        return listing_file
    except Exception as e:
        log(f"Error creating channel listing: {e}")
        return None

def handle_button_press(channel):
    global recording, press_start
    if GPIO.input(BUTTON_PIN) == GPIO.HIGH:
        press_start = time.time()
    else:
        if press_start is None:
            return
        duration = time.time() - press_start
        press_start = None
        if duration >= LONG_PRESS_DURATION:
            log("Long press detected: Restarting script")
            if recording:
                stop_multichannel_recording()
                recording = False
            cleanup_gpio()
            os.execv(sys.executable, [sys.executable] + sys.argv)
        else:
            log("Short press detected: Toggle recording")
            if recording:
                stop_multichannel_recording()
                recording = False
            else:
                channel_dir = start_multichannel_recording()
                if channel_dir:
                    recording = True

def auto_restart_recording():
    """
    Automatically restart recording if previous recording stops unexpectedly.
    
    Returns:
        str or None: The new recording directory, or None if recording failed.
    """
    log(f"Auto-restarting recording with new timestamp")
    return start_multichannel_recording()

class ExportThread(threading.Thread):
    def __init__(self, channel_dir):
        super().__init__()
        self.channel_dir = channel_dir
        
    def run(self):
        # Only create a directory listing of all recorded files
        create_directory_listing(self.channel_dir)
            
    def stop(self):
        self.join()

def main():
    global press_start, recording

    press_start = None
    recording = False

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    GPIO.setup(BUTTON_PIN, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)
    GPIO.setup(LED_PIN, GPIO.OUT)
    GPIO.output(LED_PIN, GPIO.LOW)

    GPIO.add_event_detect(BUTTON_PIN, GPIO.BOTH, callback=handle_button_press, bouncetime=200)

    log("Ready. Short press = toggle recording. Long press (3s) = restart script.")

    try:
        while True:
            time.sleep(0.5)
            # Check if recording processes are still running
            if recording and 'main_proc' in processes:
                main_proc = processes.get('main_proc')
                arecord_proc = processes.get('arecord_proc')
                any_alive = False
                if main_proc and main_proc.poll() is None:
                    any_alive = True
                if arecord_proc and arecord_proc.poll() is None:
                    any_alive = True
                if not any_alive:
                    log("Recording processes exited unexpectedly, turning off LED")
                    GPIO.output(LED_PIN, GPIO.LOW)
                    timestamp = processes.get('timestamp')
                    if timestamp:
                        channel_dir = get_channel_dir(timestamp)
                        ExportThread(channel_dir).start()
                        new_dir = auto_restart_recording()
                        if new_dir:
                            recording = True
                    processes.pop('main_proc', None)
                    processes.pop('arecord_proc', None)
                    processes.pop('timestamp', None)
    except KeyboardInterrupt:
        log("Exiting on user interrupt")
    finally:
        if recording:
            stop_multichannel_recording()
        cleanup_gpio()

if __name__ == "__main__":
    main()
