import sqlite3
import json
import pandas as pd
from datetime import datetime, timedelta
import os
from contextlib import contextmanager


class DataManager:
    def __init__(self, db_path="tracking_data.db"):
        self.db_path = db_path
        self.init_database()

    @contextmanager
    def get_db(self):
        """Context manager for database connections"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row  # Enable column access by name
        try:
            yield conn
        finally:
            conn.close()

    def init_database(self):
        """Initialize database with simplified structure"""
        with self.get_db() as conn:
            cursor = conn.cursor()

            # Main visits table - ONE ROW per visit (entry + exit)
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS visits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    track_id INTEGER NOT NULL,
                    zone_id INTEGER NOT NULL,
                    zone_name TEXT NOT NULL,
                    object_type TEXT NOT NULL,
                    entry_time TIMESTAMP NOT NULL,
                    exit_time TIMESTAMP,
                    duration_seconds REAL,
                    date TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    is_active BOOLEAN DEFAULT 1
                )
            ''')

            # Zone statistics table (calculated from visits)
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS zone_statistics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    zone_id INTEGER NOT NULL,
                    zone_name TEXT NOT NULL,
                    date TEXT NOT NULL,
                    hour INTEGER,
                    total_visitors INTEGER DEFAULT 0,
                    avg_duration_seconds REAL DEFAULT 0,
                    max_duration_seconds REAL DEFAULT 0,
                    min_duration_seconds REAL DEFAULT 0,
                    last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(zone_id, date, hour)
                )
            ''')

            # Session info table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    start_time TIMESTAMP NOT NULL,
                    end_time TIMESTAMP,
                    total_visits INTEGER DEFAULT 0,  -- Changed from total_detections
                    notes TEXT
                )
            ''')

            # Create indexes for better performance
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_visits_track ON visits(track_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_visits_zone ON visits(zone_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_visits_date ON visits(date)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_visits_active ON visits(is_active)')

            conn.commit()

    def start_session(self, session_id):
        """Start a new tracking session"""
        with self.get_db() as conn:
            cursor = conn.cursor()

            # Auto-close any orphaned sessions left open by a previous crash so the
            # dashboard's "Tracking Active" indicator does not get stuck on.
            cursor.execute('''
                UPDATE sessions
                SET end_time = start_time,
                    notes = COALESCE(notes, 'auto-closed (orphaned session)')
                WHERE end_time IS NULL
            ''')

            cursor.execute('''
                INSERT OR REPLACE INTO sessions (session_id, start_time)
                VALUES (?, ?)
            ''', (session_id, datetime.now()))
            conn.commit()

    def end_session(self, session_id):
        """End a tracking session"""
        with self.get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE sessions 
                SET end_time = ?
                WHERE session_id = ?
            ''', (datetime.now(), session_id))
            conn.commit()

    def log_zone_entry(self, track_id, zone_id, zone_name, object_type, session_id):
        """Log when an object enters a zone - creates a new visit record"""
        timestamp = datetime.now()

        with self.get_db() as conn:
            cursor = conn.cursor()

            # Check if this track already has an active visit in this zone
            cursor.execute('''
                SELECT id FROM visits 
                WHERE track_id = ? AND zone_id = ? AND is_active = 1
            ''', (track_id, zone_id))

            existing = cursor.fetchone()
            if existing:
                # Already has an active visit, skip
                return

            # Create new visit record
            cursor.execute('''
                INSERT INTO visits 
                (track_id, zone_id, zone_name, object_type, entry_time, date, session_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                track_id, zone_id, zone_name, object_type,
                timestamp,
                timestamp.strftime('%Y-%m-%d'),
                session_id
            ))

            # Update session visit count
            cursor.execute('''
                UPDATE sessions 
                SET total_visits = total_visits + 1
                WHERE session_id = ?
            ''', (session_id,))

            conn.commit()

    def log_zone_exit(self, track_id, zone_id, zone_name, duration, session_id):
        """Log when an object exits a zone - updates the visit record"""
        timestamp = datetime.now()

        with self.get_db() as conn:
            cursor = conn.cursor()

            # Find the active visit for this track in this zone
            cursor.execute('''
                SELECT id, entry_time FROM visits 
                WHERE track_id = ? AND zone_id = ? AND is_active = 1
                ORDER BY entry_time DESC LIMIT 1
            ''', (track_id, zone_id))

            visit = cursor.fetchone()
            if not visit:
                print(f"[WARNING] No active visit found for track {track_id} in zone {zone_id}")
                return

            # Update the visit record with exit information
            cursor.execute('''
                UPDATE visits 
                SET exit_time = ?, 
                    duration_seconds = ?,
                    is_active = 0
                WHERE id = ?
            ''', (timestamp, duration, visit['id']))

            # Update zone statistics
            self._update_zone_statistics(cursor, zone_id, zone_name, timestamp)

            conn.commit()

    def _update_zone_statistics(self, cursor, zone_id, zone_name, timestamp):
        """Update zone statistics based on completed visits"""
        date = timestamp.strftime('%Y-%m-%d')
        hour = timestamp.hour

        # Calculate statistics for this hour
        cursor.execute('''
            SELECT 
                COUNT(*) as visitor_count,
                AVG(duration_seconds) as avg_duration,
                MAX(duration_seconds) as max_duration,
                MIN(duration_seconds) as min_duration
            FROM visits
            WHERE zone_id = ? 
                AND date = ? 
                AND strftime('%H', entry_time) = ?
                AND duration_seconds IS NOT NULL
        ''', (zone_id, date, f"{hour:02d}"))

        stats = cursor.fetchone()

        if stats and stats['visitor_count'] > 0:
            cursor.execute('''
                INSERT OR REPLACE INTO zone_statistics
                (zone_id, zone_name, date, hour, total_visitors, 
                 avg_duration_seconds, max_duration_seconds, min_duration_seconds)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                zone_id, zone_name, date, hour,
                stats['visitor_count'],
                stats['avg_duration'] or 0,
                stats['max_duration'] or 0,
                stats['min_duration'] or 0
            ))

    def get_current_visitors_in_zones(self):
        """Get current visitors in each zone (active visits)"""
        with self.get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT 
                    zone_id, 
                    zone_name, 
                    COUNT(*) as current_count,
                    GROUP_CONCAT(object_type || ' #' || track_id) as visitors
                FROM visits
                WHERE is_active = 1
                GROUP BY zone_id, zone_name
            ''')
            return cursor.fetchall()

    def get_zone_totals_today(self):
        """Get total visitors for each zone today (from database)"""
        today = datetime.now().strftime('%Y-%m-%d')

        with self.get_db() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT 
                    zone_id,
                    zone_name,
                    COUNT(*) as total_visitors,
                    COUNT(CASE WHEN is_active = 1 THEN 1 END) as current_visitors,
                    AVG(duration_seconds) as avg_duration,
                    MAX(duration_seconds) as max_duration
                FROM visits
                WHERE date = ?
                GROUP BY zone_id, zone_name
                ORDER BY zone_id
            ''', (today,))
            return cursor.fetchall()

    def get_zone_statistics(self, zone_id=None, start_date=None, end_date=None):
        """Get comprehensive statistics for zones"""
        if start_date is None:
            start_date = (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d')
        if end_date is None:
            end_date = datetime.now().strftime('%Y-%m-%d')

        with self.get_db() as conn:
            cursor = conn.cursor()

            query = '''
                SELECT 
                    zone_id,
                    zone_name,
                    date,
                    COUNT(*) as total_visitors,
                    COUNT(CASE WHEN is_active = 1 THEN 1 END) as active_visitors,
                    AVG(duration_seconds) as avg_duration,
                    MAX(duration_seconds) as max_duration,
                    MIN(CASE WHEN duration_seconds > 0 THEN duration_seconds END) as min_duration,
                    SUM(duration_seconds) as total_duration
                FROM visits
                WHERE date BETWEEN ? AND ?
            '''

            params = [start_date, end_date]

            if zone_id is not None:
                query += ' AND zone_id = ?'
                params.append(zone_id)

            query += ' GROUP BY zone_id, zone_name, date ORDER BY date DESC, zone_id'

            cursor.execute(query, params)
            return cursor.fetchall()

    def get_visitor_details(self, zone_id=None, date=None):
        """Get detailed visitor information"""
        if date is None:
            date = datetime.now().strftime('%Y-%m-%d')

        with self.get_db() as conn:
            cursor = conn.cursor()

            query = '''
                SELECT 
                    track_id,
                    zone_id,
                    zone_name,
                    object_type,
                    entry_time,
                    exit_time,
                    duration_seconds,
                    is_active,
                    CASE 
                        WHEN is_active = 1 THEN 'Still in zone'
                        ELSE 'Completed visit'
                    END as status
                FROM visits
                WHERE date = ?
            '''

            params = [date]

            if zone_id is not None:
                query += ' AND zone_id = ?'
                params.append(zone_id)

            query += ' ORDER BY entry_time DESC'

            cursor.execute(query, params)
            return cursor.fetchall()

    def get_hourly_distribution(self, zone_id=None, date=None):
        """Get hourly visitor distribution"""
        if date is None:
            date = datetime.now().strftime('%Y-%m-%d')

        with self.get_db() as conn:
            cursor = conn.cursor()

            query = '''
                SELECT 
                    strftime('%H', entry_time) as hour,
                    zone_id,
                    zone_name,
                    COUNT(*) as visitor_count,
                    AVG(duration_seconds) as avg_duration
                FROM visits
                WHERE date = ?
                    AND duration_seconds IS NOT NULL
            '''

            params = [date]

            if zone_id is not None:
                query += ' AND zone_id = ?'
                params.append(zone_id)

            query += ' GROUP BY hour, zone_id, zone_name ORDER BY hour, zone_id'

            cursor.execute(query, params)
            return cursor.fetchall()

    def export_to_excel(self, output_path='tracking_report.xlsx', start_date=None, end_date=None):
        """Export comprehensive data to Excel with multiple sheets"""
        if start_date is None:
            start_date = (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d')
        if end_date is None:
            end_date = datetime.now().strftime('%Y-%m-%d')

        with pd.ExcelWriter(output_path, engine='openpyxl') as writer:
            # 1. All Visits
            query = '''
                SELECT 
                    track_id as 'Track ID',
                    zone_name as 'Zone',
                    object_type as 'Object Type',
                    entry_time as 'Entry Time',
                    exit_time as 'Exit Time',
                    duration_seconds as 'Duration (seconds)',
                    CASE 
                        WHEN duration_seconds IS NOT NULL THEN ROUND(duration_seconds / 60.0, 2)
                        ELSE NULL
                    END as 'Duration (minutes)',
                    CASE 
                        WHEN is_active = 1 THEN 'Active'
                        ELSE 'Completed'
                    END as 'Status',
                    date as 'Date'
                FROM visits 
                WHERE date BETWEEN ? AND ?
                ORDER BY entry_time DESC
            '''
            df_visits = pd.read_sql_query(query, sqlite3.connect(self.db_path),
                                          params=(start_date, end_date))
            df_visits.to_excel(writer, sheet_name='All Visits', index=False)

            # 2. Daily Zone Summary
            query = '''
                SELECT 
                    date as 'Date',
                    zone_name as 'Zone',
                    COUNT(*) as 'Total Visitors',
                    COUNT(CASE WHEN duration_seconds IS NOT NULL THEN 1 END) as 'Completed Visits',
                    ROUND(AVG(duration_seconds), 2) as 'Avg Duration (seconds)',
                    ROUND(AVG(duration_seconds) / 60.0, 2) as 'Avg Duration (minutes)',
                    ROUND(MAX(duration_seconds), 2) as 'Max Duration (seconds)',
                    ROUND(SUM(duration_seconds) / 3600.0, 2) as 'Total Hours'
                FROM visits
                WHERE date BETWEEN ? AND ?
                GROUP BY date, zone_id, zone_name
                ORDER BY date DESC, zone_id
            '''
            df_daily = pd.read_sql_query(query, sqlite3.connect(self.db_path),
                                         params=(start_date, end_date))
            df_daily.to_excel(writer, sheet_name='Daily Summary', index=False)

            # 3. Hourly Distribution
            query = '''
                SELECT 
                    date as 'Date',
                    strftime('%H', entry_time) || ':00' as 'Hour',
                    zone_name as 'Zone',
                    COUNT(*) as 'Visitors',
                    ROUND(AVG(duration_seconds) / 60.0, 2) as 'Avg Duration (minutes)'
                FROM visits
                WHERE date BETWEEN ? AND ?
                    AND duration_seconds IS NOT NULL
                GROUP BY date, strftime('%H', entry_time), zone_id
                ORDER BY date, strftime('%H', entry_time), zone_id
            '''
            df_hourly = pd.read_sql_query(query, sqlite3.connect(self.db_path),
                                          params=(start_date, end_date))
            df_hourly.to_excel(writer, sheet_name='Hourly Distribution', index=False)

            # 4. Zone Performance
            query = '''
                SELECT 
                    zone_name as 'Zone',
                    COUNT(DISTINCT date) as 'Days Active',
                    COUNT(*) as 'Total Visitors',
                    COUNT(CASE WHEN duration_seconds IS NOT NULL THEN 1 END) as 'Completed Visits',
                    ROUND(AVG(duration_seconds) / 60.0, 2) as 'Avg Duration (minutes)',
                    ROUND(MAX(duration_seconds) / 60.0, 2) as 'Max Duration (minutes)',
                    ROUND(SUM(duration_seconds) / 3600.0, 2) as 'Total Hours',
                    COUNT(DISTINCT track_id) as 'Unique Visitors'
                FROM visits
                WHERE date BETWEEN ? AND ?
                GROUP BY zone_id, zone_name
                ORDER BY COUNT(*) DESC
            '''
            df_performance = pd.read_sql_query(query, sqlite3.connect(self.db_path),
                                               params=(start_date, end_date))
            df_performance.to_excel(writer, sheet_name='Zone Performance', index=False)

        print(f"Excel report exported to: {output_path}")
        return output_path

    def cleanup_old_data(self, days_to_keep=30):
        """Remove data older than specified days"""
        cutoff_date = (datetime.now() - timedelta(days=days_to_keep)).strftime('%Y-%m-%d')

        with self.get_db() as conn:
            cursor = conn.cursor()

            # Delete old visits
            cursor.execute('DELETE FROM visits WHERE date < ?', (cutoff_date,))

            # Delete old statistics
            cursor.execute('DELETE FROM zone_statistics WHERE date < ?', (cutoff_date,))

            conn.commit()

            # Vacuum database to reclaim space
            conn.execute('VACUUM')

        print(f"Cleaned up data older than {cutoff_date}")

    def get_database_info(self):
        """Get information about database tables and record counts"""
        with self.get_db() as conn:
            cursor = conn.cursor()

            # Get all tables
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = cursor.fetchall()

            info = {}
            for table in tables:
                table_name = table['name']
                cursor.execute(f"SELECT COUNT(*) as count FROM {table_name}")
                count = cursor.fetchone()['count']

                # Get columns
                cursor.execute(f"PRAGMA table_info({table_name})")
                columns = [col['name'] for col in cursor.fetchall()]

                info[table_name] = {
                    'record_count': count,
                    'columns': columns
                }

            return info


# Test script
if __name__ == "__main__":
    db = DataManager()

    # Show database structure
    print("=== DATABASE STRUCTURE ===")
    info = db.get_database_info()
    for table, details in info.items():
        print(f"\nTable: {table}")
        print(f"  Records: {details['record_count']}")
        print(f"  Columns: {', '.join(details['columns'])}")

    # Test logging
    session_id = f"test_session_{int(datetime.now().timestamp())}"
    db.start_session(session_id)

    # Simulate entry
    db.log_zone_entry(
        track_id=1,
        zone_id=0,
        zone_name="Zone 1",
        object_type="Person",
        session_id=session_id
    )

    # Simulate exit after 10 seconds
    import time

    time.sleep(2)

    db.log_zone_exit(
        track_id=1,
        zone_id=0,
        zone_name="Zone 1",
        duration=10.5,
        session_id=session_id
    )

    # Show current status
    print("\n=== CURRENT VISITORS IN ZONES ===")
    for row in db.get_current_visitors_in_zones():
        print(f"{row['zone_name']}: {row['current_count']} visitors - {row['visitors']}")

    # Show today's totals
    print("\n=== TODAY'S ZONE TOTALS ===")
    for row in db.get_zone_totals_today():
        print(f"{row['zone_name']}: {row['total_visitors']} total, "
              f"{row['current_visitors']} current, "
              f"avg duration: {row['avg_duration']:.1f}s" if row['avg_duration'] else "")