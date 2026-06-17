# StationIQ

Computer-vision monitoring system for a gas/petrol station. StationIQ watches a
live RTSP camera feed, detects and tracks vehicles with YOLO, measures how long
each vehicle dwells inside user-defined zones (e.g. pump areas), stores everything
in a SQLite database, and serves a live web dashboard with stats, charts, alerts,
and Excel reports.

## Features

- Real-time vehicle detection (car / bus / truck / motorcycle) using YOLO11.
- Multi-object tracking with a custom ByteTrack implementation (persistent IDs,
  lost-track recovery, edge-track cleanup).
- Hand-drawn monitoring zones with a "10-second rule" — a vehicle must stay at
  least 10 seconds in a zone before it is counted as a visit.
- SQLite storage of visits, sessions, and per-zone statistics.
- Flask web dashboard (auto-refreshing) with live counts, hourly traffic charts,
  busiest-zone / peak-hour stats, and alerts.
- Excel report export (all visits, daily summary, hourly distribution, zone
  performance).

## Project structure

| File | Purpose |
|------|---------|
| `main.py` | Main tracker: camera → YOLO → ByteTrack → zone counting → database. |
| `bytetrack.py` | Custom ByteTrack multi-object tracker. |
| `zone_define.py` | Tool to draw, name, and save monitoring zones on the live feed. |
| `data_manager.py` | SQLite layer: visits/sessions/statistics + Excel export. |
| `dashboard.py` | Flask web app serving the dashboard and REST API. |
| `debug_counts.py` | Command-line utility to inspect database counts. |
| `start_system.py` / `start_monitoring.bat` | Launchers for tracker + dashboard. |
| `monitoring_zones.json` | Saved zone definitions. |
| `templates/`, `static/` | Dashboard HTML / CSS / JS. |

## Requirements

- Python 3.10+
- An RTSP-capable IP camera
- A YOLO11 weights file (default expected at `../Yolo-Weights/yolo11m.pt`)

Install the Python dependencies:

```bash
pip install -r requirements.txt
```

## Configuration

Camera settings are read from environment variables (loaded from a local `.env`
file). Copy the template and fill in your details:

```bash
cp .env.example .env
```

```ini
CAMERA_IP=your.camera.ip
CAMERA_PORT=554
CAMERA_USERNAME=your_username
CAMERA_PASSWORD=your_password
```

The `.env` file is gitignored and must never be committed.

## Usage

1. **Define zones** (draw polygons over the camera view, press `S` to save):

   ```bash
   python zone_define.py
   ```

2. **Start tracking:**

   ```bash
   python main.py --model ../Yolo-Weights/yolo11m.pt
   ```

   In the tracking window: `q` quit, `d` toggle debug, `e` export Excel, `i` DB info.

3. **Start the dashboard** (in another terminal):

   ```bash
   python dashboard.py
   ```

   Then open http://localhost:5000

On Windows you can launch tracker + dashboard + browser together with
`start_monitoring.bat`.

## Notes

- `tracking_data.db` is created automatically on first run and is not committed.
- The default camera credentials in `.env.example` are placeholders — set real
  values in `.env`, and avoid default passwords on the camera itself.
