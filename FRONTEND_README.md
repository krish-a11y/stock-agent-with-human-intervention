# StockAgent Web Frontend

A modern web interface for the StockAgent AI trading simulation system.

## Features

- **Real-time Market Visualization**: Live chart showing Stock A and Stock B price movements
- **AI Agent Dashboard**: Monitor all AI agents' portfolios, characters, and bankruptcy status
- **Human Trading Interface**: Participate in the market as a human investor
- **Market Events Timeline**: Track special events affecting the market
- **Control Panel**: Start, pause, resume, and stop simulations with different LLM models

## Setup Instructions

### 1. Install Backend Dependencies

```bash
cd Stockagent
pip install -r requirements.txt -r requirements-web.txt
```

### 2. Set API Keys

For GPT models:
```bash
export OPENAI_API_KEY=your_openai_api_key
```

For Gemini:
```bash
export GOOGLE_API_KEY=your_google_api_key
```

### 3. Start the Backend Server

```bash
python app.py
```

The Flask API server will start on `http://localhost:5000`

On Windows, you can also run:

```powershell
.\run_web.ps1
```

### 4. Open the Frontend

Open the Flask-served frontend in your browser:

```bash
http://localhost:5000
```

The app can still be opened directly from `index.html`, but serving it through Flask is better for phones because the frontend automatically uses the same host as the backend.

## Telegram Stock Drop Alerts

Set these environment variables before running `app.py`.

PowerShell:

```powershell
$env:TELEGRAM_BOT_TOKEN="your_bot_token"
$env:TELEGRAM_CHAT_ID="your_chat_id"
$env:TELEGRAM_DROP_THRESHOLD_PERCENT="5"
```

Bash:

```bash
export TELEGRAM_BOT_TOKEN=your_bot_token
export TELEGRAM_CHAT_ID=your_chat_id
export TELEGRAM_DROP_THRESHOLD_PERCENT=5
```

You can also enter the Telegram chat ID and bot token from the web login page. Alerts are sent when the human investor owns Stock A or Stock B and the next simulated price is predicted to fall by at least the configured percentage. Use `TELEGRAM_ALERT_COOLDOWN_SECONDS` to control repeat alerts for the same stock; the default is 60 seconds.

## Run On A Phone

1. Connect the computer and phone to the same Wi-Fi network.
2. Start the backend with `python app.py`.
3. Find the computer's LAN IP address.
4. Open `http://YOUR_COMPUTER_IP:5000` on the phone.
5. Allow port `5000` through Windows Firewall if the phone cannot connect.

## Usage

1. **Select Model**: Choose your preferred LLM (Gemini Pro, GPT-4, or GPT-3.5 Turbo)
2. **Start Simulation**: Click "Start Simulation" to begin
3. **Monitor Market**: Watch the live price chart and agent behaviors
4. **Trade**: Use the Human Investor panel to buy/sell stocks
5. **Control**: Pause, resume, or stop the simulation anytime

## Architecture

```
┌─────────────────┐
│   Frontend      │
│  (React SPA)    │
└────────┬────────┘
         │ HTTP REST API
         │
┌────────▼────────┐
│  Flask Backend  │
│   (app.py)      │
└────────┬────────┘
         │
┌────────▼────────┐
│  StockAgent     │
│  Simulation     │
│  (main.py)      │
└─────────────────┘
```

## API Endpoints

- `POST /api/start` - Start simulation with selected model
- `POST /api/pause` - Pause/resume simulation
- `POST /api/stop` - Stop simulation
- `GET /api/state` - Get current simulation state
- `POST /api/human/trade` - Execute human investor trade

### Simulation runs, replay data, and exports

The backend accepts optional run settings in `POST /api/start`; omitted settings keep the existing defaults:

```json
{
  "model": "gemini-pro",
  "agents": 5,
  "days": 100,
  "sessions": 3,
  "stock_a_initial_price": 30,
  "stock_b_initial_price": 40
}
```

Limits: 1–50 agents, 1–264 days, 1–10 sessions per day, and initial prices from 0.01 to 1,000,000. `GET /api/state` includes the active run ID and configuration.

- `GET /api/runs` - List saved simulation runs.
- `GET /api/runs/<run_id>` - Read saved price history, session portfolio snapshots, events, alerts, settings, and final agent portfolios.
- `GET /api/runs/<run_id>/replay?step=0` - Read one session snapshot and its day's events. Steps are zero-based and returned in chronological order.
- `GET /api/runs/<run_id>/analytics` - Get human and per-agent total return, maximum drawdown, per-observation volatility, and per-observation Sharpe ratio (zero risk-free rate; not annualized).
- `GET /api/runs/<run_id>/export?format=json` - Download a run as JSON.
- `GET /api/runs/<run_id>/export?format=csv` - Download session-by-session stock prices as CSV.

Run snapshots are stored as JSON files under `res/runs/` and updated after every trading session.

## Features Comparison

| Feature | CLI Version | Web Version |
|---------|-------------|-------------|
| Real-time Charts | ❌ | ✅ |
| Multiple Agents View | ❌ | ✅ |
| Pause/Resume | ❌ | ✅ |
| Human Trading UI | Text Input | Form Interface |
| Event Timeline | Console | Visual Timeline |
| Agent Monitoring | Logs | Dashboard |

## Troubleshooting

**Port Already in Use**
```bash
# Change port in app.py, line: app.run(port=5001)
```

**CORS Issues**
Make sure Flask-CORS is properly installed and the frontend is accessing the correct API URL.

**API Key Errors**
Verify your API keys are properly exported as environment variables.

## Future Enhancements

- [ ] WebSocket support for real-time updates
- [ ] Agent chat history visualization
- [ ] Export simulation data to CSV/JSON
- [ ] Multiple simulation comparison
- [ ] Advanced trading strategies configuration
- [x] Portfolio performance analytics (backend API)

## License

Same as the original StockAgent project.
