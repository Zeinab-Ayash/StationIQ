#!/usr/bin/env python3
"""
StationIQ Monitoring System - Auto Starter
This file starts both main.py and dashboard.py automatically
"""

import subprocess
import time
import os
import sys
import webbrowser

# Project folder is auto-detected as the folder containing this script.
PROJECT_FOLDER = os.path.dirname(os.path.abspath(__file__))
# Optional: point this at a virtual environment to use instead of the current Python.
# Leave as None to use the same interpreter that runs this script.
VENV_FOLDER = None


def start_system():
    print("=" * 60)
    print("Starting StationIQ Monitoring System...")
    print("=" * 60)

    # Change to project directory
    os.chdir(PROJECT_FOLDER)
    print(f"Working directory: {PROJECT_FOLDER}")

    # Resolve the Python interpreter to use
    if VENV_FOLDER:
        if os.name == 'nt':  # Windows
            python_exe = os.path.join(VENV_FOLDER, "Scripts", "python.exe")
        else:  # Linux/Mac
            python_exe = os.path.join(VENV_FOLDER, "bin", "python")

        if not os.path.exists(python_exe):
            print(f"ERROR: Virtual environment not found at {python_exe}")
            print("Please check your VENV_FOLDER path!")
            input("Press Enter to exit...")
            return
    else:
        # Use the interpreter currently running this script
        python_exe = sys.executable

    print(f"Python path: {python_exe}")

    # Start main.py (vehicle tracking)
    print("\n1. Starting Vehicle Tracking (main.py)...")
    main_process = subprocess.Popen(
        [python_exe, "main.py"],
        creationflags=subprocess.CREATE_NEW_CONSOLE  # Opens in new window
    )
    print("   ✓ Vehicle tracking started!")

    # Wait 5 seconds for main to initialize
    print("\n   Waiting 5 seconds...")
    time.sleep(5)

    # Start dashboard.py
    print("\n2. Starting Dashboard (dashboard.py)...")
    dashboard_process = subprocess.Popen(
        [python_exe, "dashboard.py"],
        creationflags=subprocess.CREATE_NEW_CONSOLE  # Opens in new window
    )
    print("   ✓ Dashboard started!")

    # Wait for dashboard to be ready
    print("\n3. Waiting for dashboard to be ready...")
    time.sleep(5)

    # Open browser
    print("\n4. Opening dashboard in browser...")
    webbrowser.open("http://localhost:5000")
    print("   ✓ Browser opened!")

    print("\n" + "=" * 60)
    print("System started successfully!")
    print("=" * 60)
    print("\nThis window will close in 10 seconds...")
    print("The monitoring system will continue running in the background.")

    # Keep window open for 10 seconds so you can read messages
    time.sleep(10)


if __name__ == "__main__":
    try:
        start_system()
    except Exception as e:
        print(f"\nERROR: {e}")
        print("\nPress Enter to exit...")
        input()