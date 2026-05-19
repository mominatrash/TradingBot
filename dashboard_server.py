# dashboard_server.py
from flask import Flask, jsonify, request, render_template_string
import logging

# إيقاف رسائل الـ Flask المزعجة في التيرمينال
log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

app = Flask(__name__)

# هنا سنخزن البيانات التي يرسلها البوت
dashboard_data = {
    "ny_time": "--:--:--",
    "timer_str": "Waiting for data...",
    "mode_label": "LIVE DASHBOARD",
    "symbols": {}
}

# واجهة المستخدم (HTML + CSS + JS) مدمجة في نفس الملف لسهولة الاستخدام
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="ltr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>ICT Judas Swing Dashboard</title>
    <style>
        body {
            background-color: #0d1117; color: #c9d1d9; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            margin: 0; padding: 20px;
        }
        .header { text-align: center; border-bottom: 2px solid #30363d; padding-bottom: 10px; margin-bottom: 20px; }
        .header h1 { color: #58a6ff; margin: 0 0 10px 0; }
        .meta-info { font-size: 1.1em; color: #8b949e; }
        .timer { color: #e3b341; font-weight: bold; }
        .grid-container { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 20px; }
        .card { background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 15px; box-shadow: 0 4px 6px rgba(0,0,0,0.3); }
        .card-header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #30363d; padding-bottom: 10px; margin-bottom: 10px; }
        .symbol-name { font-size: 1.5em; font-weight: bold; color: #79c0ff; }
        .price { font-size: 1.2em; font-weight: bold; color: #ffffff; }
        .step { margin: 5px 0; font-size: 0.95em; color: #8b949e; display: flex; align-items: center;}
        .step.done { color: #3fb950; }
        .step.active { color: #e3b341; font-weight: bold; }
        .icon { margin-right: 8px; width: 20px; display: inline-block;}
        
        /* === التصميم الجديد لشريط الحالة ومؤشر المسافة === */
        .status-container {
            display: flex; justify-content: space-between; align-items: center;
            margin-top: 15px; padding: 10px; background-color: #0d1117;
            border-left: 4px solid #58a6ff; border-radius: 4px;
        }
        .status-container.executed { border-left-color: #3fb950; }
        .status-text { font-size: 0.9em; font-weight: 500; }
        .status-text.executed { color: #3fb950; font-weight: bold; }
        
        .dist-badge {
            display: inline-flex; align-items: center; padding: 4px 10px; border-radius: 20px;
            font-size: 0.8em; font-weight: bold; background-color: #21262d; border: 1px solid #30363d;
        }
        .dist-badge.close { color: #3fb950; border-color: rgba(63,185,80,0.4); background-color: rgba(63,185,80,0.1); }
        .dist-badge.mid { color: #e3b341; border-color: rgba(227,179,65,0.4); background-color: rgba(227,179,65,0.1); }
        .dist-badge.far { color: #8b949e; border-color: rgba(139,148,158,0.4); background-color: rgba(139,148,158,0.1); }
        
        .pulse-dot { width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }
        .close .pulse-dot { background-color: #3fb950; box-shadow: 0 0 8px #3fb950; animation: pulse 1.5s infinite; }
        .mid .pulse-dot { background-color: #e3b341; }
        .far .pulse-dot { background-color: #8b949e; }
        
        @keyframes pulse {
            0% { box-shadow: 0 0 0 0 rgba(63,185,80, 0.7); }
            70% { box-shadow: 0 0 0 6px rgba(63,185,80, 0); }
            100% { box-shadow: 0 0 0 0 rgba(63,185,80, 0); }
        }
    </style>
</head>
<body>
    <div class="header">
        <h1 id="mode_label">ICT Judas Swing Dashboard</h1>
        <div class="meta-info">NY Time: <span id="ny_time">--:--:--</span> | <span id="timer_str" class="timer">Waiting for data...</span></div>
    </div>
    <div class="grid-container" id="cards-container"></div>

    <script>
        const STEPS = [
            { num: 1, text: "SCANNING FOR SWEEP" }, { num: 2, text: "SWEEP DETECTED" },
            { num: 3, text: "CHOCH / MSS CONFIRMED" }, { num: 4, text: "FVG IDENTIFIED (WAITING RETURN)" }
        ];

        function createCard(symbol, data) {
            let stepsHtml = '';
            if (data.stage === 0) { stepsHtml = '<div class="step">💤 Market currently closed.</div>'; }
            else if (data.stage === 5) { stepsHtml = '<div class="step done"><span class="icon">✅</span> TRADE EXECUTED FOR TODAY!</div>'; }
            else {
                STEPS.forEach(step => {
                    if (data.stage > step.num) stepsHtml += `<div class="step done"><span class="icon">[x]</span> ${step.text}</div>`;
                    else if (data.stage === step.num) stepsHtml += `<div class="step active"><span class="icon">▶</span> ${step.text} (Active)</div>`;
                    else stepsHtml += `<div class="step"><span class="icon">[ ]</span> ${step.text}</div>`;
                });
            }

            // === منطق مؤشر المسافة ===
            let extraBadge = '';
            if (data.stage === 4 && data.dist_pips !== null && data.dist_pips !== undefined) {
                let dist = data.dist_pips;
                let badgeClass = 'far';
                let text = 'Far 🔭';
                
                if (dist <= 3.0) { badgeClass = 'close'; text = 'Very Close 🔥'; }
                else if (dist <= 10.0) { badgeClass = 'mid'; text = 'Approaching 👀'; }
                
                extraBadge = `
                    <div class="dist-badge ${badgeClass}">
                        <div class="pulse-dot"></div>
                        ${dist.toFixed(1)} pips (${text})
                    </div>
                `;
            }

            let statusClass = data.stage === 5 ? 'status-container executed' : 'status-container';
            let textClass = data.stage === 5 ? 'status-text executed' : 'status-text';

            return `
                <div class="card" id="card-${symbol}">
                    <div class="card-header">
                        <div class="symbol-name">${symbol}</div>
                        <div class="price">${data.price.toFixed(5)}</div>
                    </div>
                    <div class="steps-container">${stepsHtml}</div>
                    <div class="${statusClass}">
                        <span class="${textClass}">Info: ${data.status}</span>
                        ${extraBadge}
                    </div>
                </div>
            `;
        }

        async function updateDashboard() {
            try {
                const response = await fetch('/api/data'); const data = await response.json();
                document.getElementById('ny_time').innerText = data.ny_time;
                document.getElementById('timer_str').innerText = data.timer_str.replace(/\[.*?\]/g, '');
                document.getElementById('mode_label').innerText = data.mode_label.replace(/\[.*?\]/g, '');
                
                const container = document.getElementById('cards-container');
                container.innerHTML = ''; 
                for (const [symbol, symData] of Object.entries(data.symbols)) {
                    container.innerHTML += createCard(symbol, symData);
                }
            } catch (error) {}
        }
        setInterval(updateDashboard, 500); updateDashboard();
    </script>
</body>
</html>
"""

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/data', methods=['GET'])
def get_data():
    return jsonify(dashboard_data)

@app.route('/api/update', methods=['POST'])
def update_data():
    global dashboard_data
    dashboard_data = request.json
    return jsonify({"success": True})

if __name__ == '__main__':
    print("\n" + "="*50)
    print("🚀 Web Dashboard is RUNNING!")
    print("👉 Open your browser and go to: http://127.0.0.1:5000")
    print("="*50 + "\n")
    app.run(host='127.0.0.1', port=5000, debug=False)