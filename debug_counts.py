import sqlite3
from datetime import datetime

# Connect to database
conn = sqlite3.connect('tracking_data.db')
cursor = conn.cursor()

today = datetime.now().strftime('%Y-%m-%d')

print("="*60)
print("DATABASE COUNT ANALYSIS")
print("="*60)

# 1. Show all zones and their visit counts
print("\n1. VISITS BY ZONE TODAY:")
cursor.execute("""
    SELECT 
        zone_id,
        zone_name,
        COUNT(*) as total_visits,
        COUNT(DISTINCT track_id) as unique_visitors
    FROM visits
    WHERE date = ?
    GROUP BY zone_id, zone_name
    ORDER BY zone_id
""", (today,))

zones = cursor.fetchall()
total_all_visits = 0
for zone in zones:
    print(f"   Zone {zone[0]} ({zone[1]}): {zone[2]} visits, {zone[3]} unique visitors")
    total_all_visits += zone[2]

print(f"\n   SUM OF ALL ZONE VISITS: {total_all_visits}")

# 2. Show unique visitors across all zones
print("\n2. UNIQUE VISITORS ACROSS ALL ZONES:")
cursor.execute("""
    SELECT COUNT(DISTINCT track_id) as unique_total
    FROM visits
    WHERE date = ?
""", (today,))
unique_total = cursor.fetchone()[0]
print(f"   Total unique visitors: {unique_total}")

# 3. Show which track IDs visited multiple zones
print("\n3. VISITORS WHO VISITED MULTIPLE ZONES:")
cursor.execute("""
    SELECT 
        track_id,
        COUNT(DISTINCT zone_id) as zones_visited,
        GROUP_CONCAT(DISTINCT zone_name) as zone_names
    FROM visits
    WHERE date = ?
    GROUP BY track_id
    HAVING zones_visited > 1
""", (today,))

multi_zone = cursor.fetchall()
for visitor in multi_zone:
    print(f"   Track {visitor[0]}: visited {visitor[1]} zones ({visitor[2]})")

# 4. Show all zones in database (including ones not displayed)
print("\n4. ALL ZONES IN DATABASE:")
cursor.execute("""
    SELECT DISTINCT zone_id, zone_name
    FROM visits
    ORDER BY zone_id
""")
all_zones = cursor.fetchall()
for zone in all_zones:
    print(f"   Zone {zone[0]}: {zone[1]}")

# 5. Show tracking sessions
print("\n5. ACTIVE TRACKING SESSIONS:")
cursor.execute("""
    SELECT session_id, start_time, end_time
    FROM sessions
    WHERE end_time IS NULL
""")
sessions = cursor.fetchall()
if sessions:
    for session in sessions:
        print(f"   Session: {session[0][:20]}... started at {session[1]}")
else:
    print("   No active sessions (tracking might be offline)")

conn.close()

print("\n" + "="*60)
print("This explains why unique visitors might be less than total zone visits!")
print("="*60)