// Gas Station Dashboard JavaScript

let trafficChart = null;
let updateInterval = null;

// Initialize dashboard when page loads
document.addEventListener('DOMContentLoaded', function() {
    initializeCharts();
    updateDashboard();

    // Set up auto-refresh every 2 seconds
    updateInterval = setInterval(updateDashboard, 2000);

    // Set default dates for reports
    document.getElementById('startDate').value = new Date(Date.now() - 7 * 24 * 60 * 60 * 1000).toISOString().split('T')[0];
    document.getElementById('endDate').value = new Date().toISOString().split('T')[0];
});

// Initialize charts
function initializeCharts() {
    const ctx = document.getElementById('trafficChart').getContext('2d');

    trafficChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: [],
            datasets: []
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    display: true,
                    position: 'top',
                    labels: {
                        color: '#f9fafb',
                        usePointStyle: true,
                        padding: 20
                    }
                },
                tooltip: {
                    mode: 'index',
                    intersect: false,
                    backgroundColor: 'rgba(31, 41, 55, 0.9)',
                    titleColor: '#f9fafb',
                    bodyColor: '#9ca3af',
                    borderColor: '#374151',
                    borderWidth: 1
                }
            },
            scales: {
                x: {
                    grid: {
                        color: 'rgba(55, 65, 81, 0.3)',
                        drawBorder: false
                    },
                    ticks: {
                        color: '#9ca3af'
                    }
                },
                y: {
                    grid: {
                        color: 'rgba(55, 65, 81, 0.3)',
                        drawBorder: false
                    },
                    ticks: {
                        color: '#9ca3af',
                        beginAtZero: true
                    }
                }
            },
            interaction: {
                mode: 'nearest',
                axis: 'x',
                intersect: false
            },
            animation: {
                duration: 750
            }
        }
    });
}

// Update dashboard data
async function updateDashboard() {
    try {
        // Get current stats
        const response = await fetch('/api/current_stats');
        const data = await response.json();

        // Update total visitors
        document.getElementById('uniqueVisitors').textContent = data.unique_visitors || 0;
        document.getElementById('totalVisits').textContent = data.total_visits || 0;

        // Update tracking status
        updateTrackingStatus(data.tracking_active);

        // Update zone cards
        updateZoneCards(data.zones);

        // Update quick stats
        document.getElementById('peakHour').textContent = data.peak_hour;
        document.getElementById('busiestZone').textContent = data.busiest_zone;

        // Update hourly chart
        await updateHourlyChart();

        // Check for alerts
        await checkAlerts();

    } catch (error) {
        console.error('Error updating dashboard:', error);
        // Update status to show disconnected
        updateTrackingStatus(false);
    }
}

// Update tracking system status
function updateTrackingStatus(isActive) {
    const statusElement = document.getElementById('trackingStatus');
    const statusText = statusElement.querySelector('.status-text');

    if (isActive) {
        statusElement.className = 'tracking-status active';
        statusText.textContent = 'Tracking Active';
    } else {
        statusElement.className = 'tracking-status inactive';
        statusText.textContent = 'Tracking Offline';
    }
}

// Update zone cards
function updateZoneCards(zones) {
    const container = document.getElementById('zoneCards');
    container.innerHTML = '';

    Object.keys(zones).forEach(zoneId => {
        const zone = zones[zoneId];
        const isActive = zone.current_count > 0;

        const cardHtml = `
            <div class="col-md-4 mb-3">
                <div class="card zone-card ${isActive ? 'zone-active' : ''}">
                    <div class="zone-card-header">
                        <h5>${zone.zone_name.toUpperCase()}</h5>
                        <small>Zone ${parseInt(zoneId) + 1}</small>
                    </div>
                    <div class="card-body">
                        <div class="zone-stats">
                            <div class="zone-stat-item">
                                <span class="zone-stat-label">Today Total</span>
                                <span class="zone-stat-value">${zone.total_today}</span>
                            </div>
                            <div class="zone-stat-item zone-current">
                                <span class="zone-stat-label">Now</span>
                                <span class="zone-stat-value">${zone.current_count}</span>
                            </div>
                            <div class="zone-stat-item">
                                <span class="zone-stat-label">Avg Duration</span>
                                <span class="zone-stat-value">${formatDuration(zone.avg_duration)}</span>
                            </div>
                            <div class="zone-stat-item">
                                <span class="zone-stat-label">Max Duration</span>
                                <span class="zone-stat-value">${formatDuration(zone.max_duration)}</span>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        `;

        container.innerHTML += cardHtml;
    });
}

// Update hourly chart
async function updateHourlyChart() {
    try {
        const response = await fetch('/api/hourly_data');
        const data = await response.json();

        // Prepare datasets
        const datasets = [];
        const colors = ['#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6'];
        let colorIndex = 0;

        for (const [zoneName, values] of Object.entries(data.datasets)) {
            datasets.push({
                label: zoneName,
                data: values,
                borderColor: colors[colorIndex % colors.length],
                backgroundColor: colors[colorIndex % colors.length] + '20',
                borderWidth: 2,
                tension: 0.4,
                fill: true
            });
            colorIndex++;
        }

        // Update chart
        trafficChart.data.labels = data.labels;
        trafficChart.data.datasets = datasets;
        trafficChart.update();

    } catch (error) {
        console.error('Error updating chart:', error);
    }
}

// Check for alerts
async function checkAlerts() {
    try {
        const response = await fetch('/api/alerts');
        const alerts = await response.json();

        const alertsSection = document.getElementById('alertsSection');
        const alertBox = document.getElementById('alertBox');
        const alertStatus = document.getElementById('alertStatus');

        if (alerts.length > 0) {
            alertsSection.style.display = 'block';
            alertBox.innerHTML = '';

            alerts.forEach(alert => {
                const alertClass = alert.type === 'warning' ? 'alert-warning' : 'alert-info';
                alertBox.className = `alert ${alertClass} alert-dismissible`;
                alertBox.innerHTML += `
                    <strong>${alert.type === 'warning' ? '⚠️ Warning:' : 'ℹ️ Info:'}</strong> ${alert.message}<br>
                `;
            });

            alertStatus.textContent = '⚠️ Check Alerts';
            alertStatus.className = 'text-warning';
        } else {
            alertsSection.style.display = 'none';
            alertStatus.textContent = '✅ All Good';
            alertStatus.className = 'text-success';
        }

    } catch (error) {
        console.error('Error checking alerts:', error);
    }
}

// Format duration
function formatDuration(seconds) {
    if (!seconds || seconds === 0) return '0s';

    if (seconds < 60) {
        return `${Math.round(seconds)}s`;
    } else if (seconds < 3600) {
        return `${Math.round(seconds / 60)}m`;
    } else {
        return `${Math.round(seconds / 3600)}h`;
    }
}

// Show reports modal
function showReports() {
    const modal = new bootstrap.Modal(document.getElementById('reportsModal'));
    modal.show();
    generateReport();
}

// Generate report
async function generateReport() {
    const startDate = document.getElementById('startDate').value;
    const endDate = document.getElementById('endDate').value;
    const reportContent = document.getElementById('reportContent');

    reportContent.innerHTML = '<div class="text-center"><div class="loading"></div> Loading report...</div>';

    try {
        const response = await fetch(`/api/daily_report?start_date=${startDate}&end_date=${endDate}`);
        const data = await response.json();

        // Group data by date
        const groupedData = {};
        data.forEach(row => {
            if (!groupedData[row.date]) {
                groupedData[row.date] = [];
            }
            groupedData[row.date].push(row);
        });

        // Generate HTML table
        let html = '<div class="table-responsive"><table class="table table-dark table-striped">';
        html += '<thead><tr><th>Date</th><th>Zone</th><th>Total Visits</th><th>Avg Duration</th></tr></thead><tbody>';

        for (const [date, zones] of Object.entries(groupedData)) {
            zones.forEach((zone, index) => {
                html += `<tr>`;
                if (index === 0) {
                    html += `<td rowspan="${zones.length}">${date}</td>`;
                }
                html += `<td>${zone.zone_name}</td>`;
                html += `<td>${zone.total_visits}</td>`;
                html += `<td>${formatDuration(zone.avg_duration)}</td>`;
                html += `</tr>`;
            });
        }

        html += '</tbody></table></div>';

        // Add summary
        const totalVisits = data.reduce((sum, row) => sum + row.total_visits, 0);
        html += `<div class="alert alert-info mt-3">
            <strong>Summary:</strong> Total visits across all zones: ${totalVisits}
        </div>`;

        reportContent.innerHTML = html;

    } catch (error) {
        reportContent.innerHTML = '<div class="alert alert-danger">Error loading report</div>';
        console.error('Error generating report:', error);
    }
}

// Export report - Fixed to prevent update freeze
async function exportReport(format) {
    const startDate = document.getElementById('startDate').value;
    const endDate = document.getElementById('endDate').value;

    // Create a temporary iframe to handle download without leaving page
    const iframe = document.createElement('iframe');
    iframe.style.display = 'none';
    iframe.src = `/api/export_report?type=daily&start_date=${startDate}&end_date=${endDate}`;
    document.body.appendChild(iframe);

    // Remove iframe after download starts
    setTimeout(() => {
        document.body.removeChild(iframe);
    }, 5000);
}

// Ensure updates continue even after modal interactions
document.addEventListener('hidden.bs.modal', function () {
    // Restart updates if they were stopped
    if (!updateInterval) {
        updateInterval = setInterval(updateDashboard, 2000);
    }
});

// Show calendar (placeholder)
function showCalendar() {
    alert('Calendar view coming soon! This will show a monthly overview of traffic patterns.');
}

// Show settings (placeholder)
function showSettings() {
    alert('Settings panel coming soon! You will be able to:\n- Configure alert thresholds\n- Customize zone names\n- Set business hours\n- Manage user access');
}

// Exit dashboard
async function exitDashboard() {
    if (confirm('Are you sure you want to exit the dashboard?')) {
        try {
            // Stop the update interval
            if (updateInterval) {
                clearInterval(updateInterval);
                updateInterval = null;
            }

            // Show shutdown message
            document.body.innerHTML = `
                <div style="display: flex; justify-content: center; align-items: center; height: 100vh; background: #111827;">
                    <div style="text-align: center; color: white;">
                        <h2>Dashboard Shutting Down...</h2>
                        <p>You can close this window now.</p>
                    </div>
                </div>
            `;

            // Send shutdown request
            await fetch('/api/shutdown', { method: 'POST' });

            // Try to close the window (may not work in all browsers)
            setTimeout(() => {
                window.close();
            }, 1000);

        } catch (error) {
            console.error('Error shutting down:', error);
            alert('Please press Ctrl+C in the terminal to stop the server.');
        }
    }
}

// Add pulse animation styles
const style = document.createElement('style');
style.textContent = `
    @keyframes pulse {
        0% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.7); }
        70% { box-shadow: 0 0 0 10px rgba(16, 185, 129, 0); }
        100% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }
    }
`;
document.head.appendChild(style);