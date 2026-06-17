from flask import Flask, render_template, jsonify, request, send_file
from flask_cors import CORS
import sqlite3
import json
from datetime import datetime, timedelta
import pandas as pd
import os

app = Flask(__name__)
CORS(app)

# Database path
DB_PATH = "tracking_data.db"


def get_db_connection():
    """Create database connection"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('index.html')


@app.route('/api/current_stats')
def get_current_stats():
    """Get current statistics for all zones"""
    conn = get_db_connection()
    cursor = conn.cursor()

    # Get current visitors in each zone
    cursor.execute("""
        SELECT 
            zone_id,
            zone_name,
            COUNT(*) as current_count
        FROM visits
        WHERE is_active = 1
        GROUP BY zone_id, zone_name
    """)
    current_visitors = cursor.fetchall()

    # Get today's statistics
    today = datetime.now().strftime('%Y-%m-%d')
    cursor.execute("""
        SELECT 
            zone_id,
            zone_name,
            COUNT(*) as total_today,
            AVG(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as avg_duration,
            MAX(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as max_duration,
            MIN(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as min_duration
        FROM visits
        WHERE date = ?
        GROUP BY zone_id, zone_name
    """, (today,))
    today_stats = cursor.fetchall()

    # Get total visitors today across all zones (unique visitors)
    cursor.execute("""
        SELECT COUNT(DISTINCT track_id) as unique_visitors
        FROM visits
        WHERE date = ?
    """, (today,))
    unique_visitors = cursor.fetchone()['unique_visitors']

    # Get total visits (all zone entries)
    cursor.execute("""
        SELECT COUNT(*) as total_visits
        FROM visits
        WHERE date = ?
    """, (today,))
    total_visits = cursor.fetchone()['total_visits']

    # Check if tracking system is active
    cursor.execute("""
        SELECT COUNT(*) as active_sessions
        FROM sessions
        WHERE end_time IS NULL
    """)
    tracking_active = cursor.fetchone()['active_sessions'] > 0

    # Combine data
    zones_data = {}
    for row in today_stats:
        zones_data[row['zone_id']] = {
            'zone_name': row['zone_name'],
            'total_today': row['total_today'],
            'avg_duration': round(row['avg_duration'], 1) if row['avg_duration'] else 0,
            'max_duration': round(row['max_duration'], 1) if row['max_duration'] else 0,
            'min_duration': round(row['min_duration'], 1) if row['min_duration'] else 0,
            'current_count': 0
        }

    # Add current counts
    for row in current_visitors:
        if row['zone_id'] in zones_data:
            zones_data[row['zone_id']]['current_count'] = row['current_count']

    # Get peak hour
    cursor.execute("""
        SELECT 
            strftime('%H', entry_time) as hour,
            COUNT(*) as count
        FROM visits
        WHERE date = ?
        GROUP BY hour
        ORDER BY count DESC
        LIMIT 1
    """, (today,))
    peak_hour_data = cursor.fetchone()
    peak_hour = f"{peak_hour_data['hour']}:00" if peak_hour_data else "N/A"

    # Get busiest zone
    cursor.execute("""
        SELECT 
            zone_name,
            COUNT(*) as count
        FROM visits
        WHERE date = ?
        GROUP BY zone_name
        ORDER BY count DESC
        LIMIT 1
    """, (today,))
    busiest_zone_data = cursor.fetchone()
    busiest_zone = busiest_zone_data['zone_name'] if busiest_zone_data else "N/A"

    conn.close()

    return jsonify({
        'zones': zones_data,
        'unique_visitors': unique_visitors,
        'total_visits': total_visits,
        'peak_hour': peak_hour,
        'busiest_zone': busiest_zone,
        'tracking_active': tracking_active,
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    })


@app.route('/api/hourly_data')
def get_hourly_data():
    """Get hourly traffic data for charts"""
    conn = get_db_connection()
    cursor = conn.cursor()

    today = datetime.now().strftime('%Y-%m-%d')

    # Get hourly data for each zone
    cursor.execute("""
        SELECT 
            strftime('%H', entry_time) as hour,
            zone_name,
            COUNT(*) as count
        FROM visits
        WHERE date = ?
        GROUP BY hour, zone_name
        ORDER BY hour
    """, (today,))

    hourly_data = cursor.fetchall()

    # Format data for Chart.js
    chart_data = {
        'labels': [f"{i:02d}:00" for i in range(24)],
        'datasets': {}
    }

    # Organize data by zone
    for row in hourly_data:
        zone_name = row['zone_name']
        hour = int(row['hour'])

        if zone_name not in chart_data['datasets']:
            chart_data['datasets'][zone_name] = [0] * 24

        chart_data['datasets'][zone_name][hour] = row['count']

    conn.close()

    return jsonify(chart_data)


@app.route('/api/zone_report/<int:zone_id>')
def get_zone_report(zone_id):
    """Get detailed report for a specific zone"""
    conn = get_db_connection()
    cursor = conn.cursor()

    date_filter = request.args.get('date', datetime.now().strftime('%Y-%m-%d'))

    # Get zone statistics
    cursor.execute("""
        SELECT 
            zone_name,
            COUNT(*) as total_visits,
            AVG(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as avg_duration,
            MAX(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as max_duration,
            MIN(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as min_duration,
            COUNT(DISTINCT track_id) as unique_visitors
        FROM visits
        WHERE zone_id = ? AND date = ?
        GROUP BY zone_id, zone_name
    """, (zone_id, date_filter))

    stats = cursor.fetchone()

    # Get hourly distribution
    cursor.execute("""
        SELECT 
            strftime('%H', entry_time) as hour,
            COUNT(*) as count
        FROM visits
        WHERE zone_id = ? AND date = ?
        GROUP BY hour
        ORDER BY hour
    """, (zone_id, date_filter))

    hourly_dist = cursor.fetchall()

    conn.close()

    return jsonify({
        'stats': dict(stats) if stats else {},
        'hourly_distribution': [dict(row) for row in hourly_dist]
    })


@app.route('/api/daily_report')
def get_daily_report():
    """Get daily report data"""
    conn = get_db_connection()
    cursor = conn.cursor()

    # Get date range from query params
    start_date = request.args.get('start_date', (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d'))
    end_date = request.args.get('end_date', datetime.now().strftime('%Y-%m-%d'))

    cursor.execute("""
        SELECT 
            date,
            zone_name,
            COUNT(*) as total_visits,
            AVG(CASE WHEN duration_seconds IS NOT NULL THEN duration_seconds END) as avg_duration
        FROM visits
        WHERE date BETWEEN ? AND ?
        GROUP BY date, zone_name
        ORDER BY date DESC, zone_name
    """, (start_date, end_date))

    daily_data = cursor.fetchall()
    conn.close()

    return jsonify([dict(row) for row in daily_data])


@app.route('/api/monthly_report')
def get_monthly_report():
    """Get monthly aggregated data"""
    conn = get_db_connection()
    cursor = conn.cursor()

    # Get current month
    current_month = datetime.now().strftime('%Y-%m')

    cursor.execute("""
        SELECT 
            date,
            COUNT(*) as total_visits,
            COUNT(DISTINCT track_id) as unique_visitors
        FROM visits
        WHERE strftime('%Y-%m', date) = ?
        GROUP BY date
        ORDER BY date
    """, (current_month,))

    monthly_data = cursor.fetchall()
    conn.close()

    return jsonify([dict(row) for row in monthly_data])


@app.route('/api/export_report')
def export_report():
    """Export data to Excel"""
    report_type = request.args.get('type', 'daily')
    start_date = request.args.get('start_date', (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d'))
    end_date = request.args.get('end_date', datetime.now().strftime('%Y-%m-%d'))

    # Import the data manager
    from data_manager import DataManager
    db = DataManager()

    # Generate filename
    filename = f"gas_station_report_{report_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    filepath = db.export_to_excel(filename, start_date, end_date)

    return send_file(filepath, as_attachment=True)


@app.route('/api/alerts')
def get_alerts():
    """Get system alerts"""
    conn = get_db_connection()
    cursor = conn.cursor()

    alerts = []

    # Check for zones with high occupancy
    cursor.execute("""
        SELECT zone_name, COUNT(*) as current_count
        FROM visits
        WHERE is_active = 1
        GROUP BY zone_name
        HAVING current_count > 10
    """)

    high_occupancy = cursor.fetchall()
    for zone in high_occupancy:
        alerts.append({
            'type': 'warning',
            'message': f"{zone['zone_name']} has high occupancy: {zone['current_count']} vehicles"
        })

    # Check for long dwells
    cursor.execute("""
        SELECT zone_name, track_id, 
               (julianday('now') - julianday(entry_time)) * 24 * 60 as minutes_elapsed
        FROM visits
        WHERE is_active = 1 AND minutes_elapsed > 30
    """)

    long_dwells = cursor.fetchall()
    for dwell in long_dwells:
        alerts.append({
            'type': 'info',
            'message': f"Vehicle {dwell['track_id']} has been in {dwell['zone_name']} for {int(dwell['minutes_elapsed'])} minutes"
        })

    conn.close()

    return jsonify(alerts)


@app.route('/api/shutdown', methods=['POST'])
def shutdown():
    """Shutdown the dashboard server"""
    func = request.environ.get('werkzeug.server.shutdown')
    if func is None:
        # For newer versions of Flask
        os._exit(0)
    else:
        func()
    return jsonify({'status': 'Dashboard shutting down...'})


if __name__ == '__main__':
    print("\n" + "=" * 60)
    print("GAS STATION MONITORING DASHBOARD")
    print("=" * 60)
    print("Dashboard is starting...")
    print("\n✅ Open your browser and go to: http://localhost:5000")
    print("\n⚠️  To stop the dashboard:")
    print("   - Press Ctrl+C in this terminal")
    print("   - Or use the Exit button in the dashboard")
    print("=" * 60 + "\n")

    app.run(debug=False, host='0.0.0.0', port=5000)