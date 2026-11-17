import os
import csv
import io
import json
import uuid
import math
import statistics
from datetime import datetime, timezone
from flask import Flask, jsonify, request, send_from_directory, Response
from flask_cors import CORS
import threading
import queue
import random
import pandas as pd
import time

import util
from agent import Agent
from secretary import Secretary
from stock import Stock
from log.custom_logger import log
from record import create_stock_record, create_trade_record, AgentRecordDaily, create_agentses_record
from telegram_alerts import configure_telegram, get_telegram_settings, send_telegram_message

app = Flask(__name__)
CORS(app)

@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

# Global state
simulation_state = {
    "running": False,
    "paused": False,
    "current_day": 0,
    "current_session": 0,
    "stock_a_price": util.STOCK_A_INITIAL_PRICE,
    "stock_b_price": util.STOCK_B_INITIAL_PRICE,
    "agents": [],
    "price_history_a": [],
    "price_history_b": [],
    "events": [],
    "alerts": [],
    "stock_a_deals": {"sell": [], "buy": []},
    "stock_b_deals": {"sell": [], "buy": []},
    "human_investor": {
        "cash": 100000,
        "stock_a": 0,
        "stock_b": 0
    }
}

message_queue = queue.Queue()
last_alert_sent_at = {"A": 0, "B": 0}
RUNS_DIR = os.path.join(app.root_path, "res", "runs")
run_lock = threading.RLock()
DEFAULT_REPAYMENT_DAYS = tuple(util.REPAYMENT_DAYS)

def persist_run_snapshot():
    """Persist a self-contained snapshot so finished simulations can be replayed/exported."""
    with run_lock:
        run = simulation_state.get("run_record")
        if not run:
            return
        run["updated_at"] = datetime.now(timezone.utc).isoformat()
        run["status"] = "running" if simulation_state["running"] else ("paused" if simulation_state["paused"] else "finished")
        run["day"] = simulation_state["current_day"]
        run["session"] = simulation_state["current_session"]
        run["prices_a"] = list(simulation_state["price_history_a"])
        run["prices_b"] = list(simulation_state["price_history_b"])
        run["events"] = list(simulation_state["events"])
        run["alerts"] = list(simulation_state["alerts"])
        run["analytics"] = build_run_analytics(run)
        run["agents"] = [{"order": a.order, "character": a.character, "cash": a.cash,
                           "stock_a": a.stock_a_amount, "stock_b": a.stock_b_amount,
                           "total_value": a.get_total_proper(simulation_state["stock_a_price"], simulation_state["stock_b_price"]),
                           "is_bankrupt": a.is_bankrupt} for a in simulation_state["agents"]]
        os.makedirs(RUNS_DIR, exist_ok=True)
        path = os.path.join(RUNS_DIR, f"{run['id']}.json")
        temp_path = path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(run, handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)

def performance_metrics(values, initial_value=None):
    values = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    if not values:
        return {"observations": 0, "initial_value": initial_value, "final_value": None,
                "total_return_percent": None, "max_drawdown_percent": None,
                "volatility_per_observation_percent": None, "sharpe_ratio_per_observation": None}
    start_value = float(initial_value if initial_value is not None else values[0])
    final_value = values[-1]
    full_series = [start_value] + values
    returns = [(current / previous) - 1 for previous, current in zip(full_series, full_series[1:]) if previous > 0]
    peak = start_value
    max_drawdown = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak)
    volatility = statistics.pstdev(returns) if len(returns) > 1 else 0.0
    average_return = statistics.mean(returns) if returns else 0.0
    return {
        "observations": len(values),
        "initial_value": round(start_value, 2),
        "final_value": round(final_value, 2),
        "total_return_percent": round(((final_value / start_value) - 1) * 100, 4) if start_value else None,
        "max_drawdown_percent": round(max_drawdown * 100, 4),
        "volatility_per_observation_percent": round(volatility * 100, 4),
        "sharpe_ratio_per_observation": round(average_return / volatility, 4) if volatility else None,
    }

def build_run_analytics(run):
    points = run.get("portfolio_history", [])
    human_values = [point.get("human", {}).get("total_value") for point in points]
    human_initial = run.get("initial_portfolios", {}).get("human", 100000)
    analytics = {"human_investor": performance_metrics(human_values, human_initial), "agents": {}}
    agent_initials = run.get("initial_portfolios", {}).get("agents", {})
    all_orders = set(agent_initials)
    for point in points:
        all_orders.update(point.get("agents", {}).keys())
    for order in sorted(all_orders, key=lambda item: int(item)):
        values = [point.get("agents", {}).get(order, {}).get("total_value") for point in points]
        analytics["agents"][order] = performance_metrics(values, agent_initials.get(order))
    return analytics

def list_saved_runs():
    os.makedirs(RUNS_DIR, exist_ok=True)
    runs = []
    for name in os.listdir(RUNS_DIR):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(RUNS_DIR, name), encoding="utf-8") as handle:
                run = json.load(handle)
            runs.append({key: run.get(key) for key in ("id", "model", "status", "started_at", "updated_at", "day", "config")})
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(runs, key=lambda item: item.get("started_at") or "", reverse=True)

def get_alert_cooldown_seconds():
    try:
        return int(os.getenv("TELEGRAM_ALERT_COOLDOWN_SECONDS", "60"))
    except ValueError:
        return 60

def get_agent(all_agents, order):
    for agent in all_agents:
        if agent.order == order:
            return agent
    return None

def predict_next_price(current_price):
    return max(1, current_price * random.uniform(0.8, 1.2))

def build_predicted_drop_alert_message(stock_name, current_price, predicted_price, amount, drop_percent, date, session):
    return (
        "StockAgent prediction alert\n"
        f"Stock {stock_name} is predicted to drop {drop_percent:.2f}% "
        f"from {current_price:.2f} to {predicted_price:.2f}.\n"
        f"You currently hold {amount} shares.\n"
        f"Simulation day {date}, session {session}."
    )

def maybe_send_predicted_drop_alert(stock_name, current_price, date, session):
    if current_price <= 0:
        return

    holding_key = f"stock_{stock_name.lower()}"
    held_amount = simulation_state["human_investor"].get(holding_key, 0)
    if held_amount <= 0:
        return

    settings = get_telegram_settings()
    predicted_price = predict_next_price(current_price)
    if predicted_price >= current_price:
        return

    drop_percent = ((current_price - predicted_price) / current_price) * 100
    if drop_percent < settings["drop_threshold_percent"]:
        return

    now = time.time()
    cooldown = get_alert_cooldown_seconds()
    if now - last_alert_sent_at.get(stock_name, 0) < cooldown:
        return

    message = build_predicted_drop_alert_message(
        stock_name,
        current_price,
        predicted_price,
        held_amount,
        drop_percent,
        date,
        session,
    )
    result = send_telegram_message(message)

    alert = {
        "id": f"{stock_name}-{date}-{session}-{round(drop_percent, 4)}",
        "stock": stock_name,
        "type": "prediction",
        "day": date,
        "session": session,
        "current_price": current_price,
        "predicted_price": predicted_price,
        "drop_percent": drop_percent,
        "held_amount": held_amount,
        "telegram_sent": result["success"],
        "telegram_error": result.get("error", ""),
        "resolved": False,
        "resolution": "",
    }
    simulation_state["alerts"].append(alert)
    simulation_state["alerts"] = simulation_state["alerts"][-25:]
    simulation_state["events"].append({
        "day": date,
        "message": (
            f"Stock {stock_name} is predicted to drop {drop_percent:.2f}% "
            f"to {predicted_price:.2f}. Telegram sent: {result['success']}"
        )
    })
    last_alert_sent_at[stock_name] = now

def resolve_prediction_alerts_for_stock(stock_name, resolution):
    for alert in simulation_state["alerts"]:
        if alert.get("stock") == stock_name and not alert.get("resolved", False):
            alert["resolved"] = True
            alert["resolution"] = resolution

def handle_action(action, stock_deals, all_agents, stock, session):
    try:
        if action["action_type"] == "buy":
            for sell_action in stock_deals["sell"][:]:
                if action["price"] == sell_action["price"]:
                    close_amount = min(action["amount"], sell_action["amount"])
                    get_agent(all_agents, action["agent"]).buy_stock(stock.name, close_amount, action["price"])
                    if not sell_action["agent"] == -1:
                        get_agent(all_agents, sell_action["agent"]).sell_stock(stock.name, close_amount, action["price"])
                    stock.add_session_deal({"price": action["price"], "amount": close_amount})
                    create_trade_record(action["date"], session, stock.name, action["agent"], sell_action["agent"],
                                        close_amount, action["price"])

                    if action["amount"] > close_amount:
                        stock_deals["sell"].remove(sell_action)
                        action["amount"] -= close_amount
                    else:
                        sell_action["amount"] -= close_amount
                        return
            stock_deals["buy"].append(action)
        else:
            for buy_action in stock_deals["buy"][:]:
                if action["price"] == buy_action["price"]:
                    close_amount = min(action["amount"], buy_action["amount"])
                    get_agent(all_agents, action["agent"]).sell_stock(stock.name, close_amount, action["price"])
                    get_agent(all_agents, buy_action["agent"]).buy_stock(stock.name, close_amount, action["price"])
                    stock.add_session_deal({"price": action["price"], "amount": close_amount})
                    create_trade_record(action["date"], session, stock.name, buy_action["agent"], action["agent"],
                                        close_amount, action["price"])

                    if action["amount"] > close_amount:
                        stock_deals["buy"].remove(buy_action)
                        action["amount"] -= close_amount
                    else:
                        buy_action["amount"] -= close_amount
                        return
            stock_deals["sell"].append(action)
    except Exception as e:
        log.logger.error(f"handle_action error: {e}")

def simulation_loop(model_name):
    global simulation_state

    config = simulation_state["run_record"]["config"]
    # A per-run config avoids leaking custom settings into later runs.
    util.AGENTS_NUM = config["agents"]
    util.TOTAL_DATE = config["days"]
    util.TOTAL_SESSION = config["sessions"]
    util.STOCK_A_INITIAL_PRICE = config["stock_a_initial_price"]
    util.STOCK_B_INITIAL_PRICE = config["stock_b_initial_price"]
    util.REPAYMENT_DAYS = [day for day in DEFAULT_REPAYMENT_DAYS if day <= util.TOTAL_DATE]
    util.LOAN_RATE = [0.027, 0.03, 0.033]

    secretary = Secretary(model_name)
    stock_a = Stock("A", util.STOCK_A_INITIAL_PRICE, 0, is_new=False)
    stock_b = Stock("B", util.STOCK_B_INITIAL_PRICE, 0, is_new=False)
    
    all_agents = []
    for i in range(util.AGENTS_NUM):
        agent = Agent(i, stock_a.get_price(), stock_b.get_price(), secretary, model_name)
        all_agents.append(agent)
    
    simulation_state["agents"] = all_agents
    run_record = simulation_state["run_record"]
    run_record["initial_portfolios"] = {
        "human": simulation_state["human_investor"]["cash"],
        "agents": {str(agent.order): agent.get_total_proper(stock_a.get_price(), stock_b.get_price()) for agent in all_agents},
    }
    run_record["portfolio_history"] = []
    last_day_forum_message = []
    
    for date in range(1, util.TOTAL_DATE + 1):
        if not simulation_state["running"]:
            break
            
        while simulation_state["paused"]:
            time.sleep(0.1)
            if not simulation_state["running"]:
                break
        
        simulation_state["current_day"] = date
        simulation_state["stock_a_deals"]["sell"].clear()
        simulation_state["stock_a_deals"]["buy"].clear()
        simulation_state["stock_b_deals"]["buy"].clear()
        simulation_state["stock_b_deals"]["sell"].clear()
        
        # Check loan repayment
        for agent in all_agents[:]:
            agent.chat_history.clear()
            agent.loan_repayment(date)
        
        if date in util.REPAYMENT_DAYS:
            for agent in all_agents[:]:
                agent.interest_payment()
        
        # Handle bankruptcy
        for agent in all_agents[:]:
            if agent.is_bankrupt:
                quit_sig = agent.bankrupt_process(stock_a.get_price(), stock_b.get_price())
                if quit_sig:
                    agent.quit = True
                    all_agents.remove(agent)
        
        # Special events
        if date == util.EVENT_1_DAY:
            util.LOAN_RATE = util.EVENT_1_LOAN_RATE
            last_day_forum_message.append({"name": -1, "message": util.EVENT_1_MESSAGE})
            simulation_state["events"].append({
                "day": date,
                "message": util.EVENT_1_MESSAGE
            })
        if date == util.EVENT_2_DAY:
            util.LOAN_RATE = util.EVENT_2_LOAN_RATE
            last_day_forum_message.append({"name": -1, "message": util.EVENT_2_MESSAGE})
            simulation_state["events"].append({
                "day": date,
                "message": util.EVENT_2_MESSAGE
            })
        
        # Agent loan decisions
        for agent in all_agents:
            agent.plan_loan(date, stock_a.get_price(), stock_b.get_price(), last_day_forum_message)
        
        # Trading sessions
        for session in range(1, util.TOTAL_SESSION + 1):
            simulation_state["current_session"] = session
            
            sequence = list(range(len(all_agents)))
            random.shuffle(sequence)
            
            for i in sequence:
                agent = all_agents[i]
                action = agent.plan_stock(date, session, stock_a, stock_b, 
                                         simulation_state["stock_a_deals"], 
                                         simulation_state["stock_b_deals"])
                action["agent"] = agent.order
                action["date"] = date
                
                if not action["action_type"] == "no":
                    if action["stock"] == 'A':
                        handle_action(action, simulation_state["stock_a_deals"], all_agents, stock_a, session)
                    else:
                        handle_action(action, simulation_state["stock_b_deals"], all_agents, stock_b, session)
            
            stock_a.update_price(date)
            stock_b.update_price(date)

            maybe_send_predicted_drop_alert("A", stock_a.get_price(), date, session)
            maybe_send_predicted_drop_alert("B", stock_b.get_price(), date, session)
            
            simulation_state["stock_a_price"] = stock_a.get_price()
            simulation_state["stock_b_price"] = stock_b.get_price()
            simulation_state["price_history_a"].append(stock_a.get_price())
            simulation_state["price_history_b"].append(stock_b.get_price())

            active_agents = {str(agent.order): agent for agent in all_agents}
            agent_values = {}
            for order, initial_value in run_record["initial_portfolios"]["agents"].items():
                agent = active_agents.get(order)
                agent_values[order] = {
                    "total_value": agent.get_total_proper(stock_a.get_price(), stock_b.get_price()) if agent else 0,
                    "bankrupt": agent.is_bankrupt if agent else True,
                }
            human = simulation_state["human_investor"]
            run_record["portfolio_history"].append({
                "day": date,
                "session": session,
                "stock_a_price": stock_a.get_price(),
                "stock_b_price": stock_b.get_price(),
                "human": {"total_value": human["cash"] + human["stock_a"] * stock_a.get_price() + human["stock_b"] * stock_b.get_price()},
                "agents": agent_values,
            })

            persist_run_snapshot()
            
            create_stock_record(date, session, stock_a.get_price(), stock_b.get_price())
            time.sleep(0.1)  # Slow down for visualization
        
        # End of day forum messages
        last_day_forum_message.clear()
        for agent in all_agents:
            message = agent.post_message()
            last_day_forum_message.append({"name": agent.order, "message": message})
    
    simulation_state["running"] = False
    persist_run_snapshot()

@app.route('/api/start', methods=['POST'])
def start_simulation():
    if simulation_state["running"]:
        return jsonify({"error": "Simulation already running"}), 400
    
    data = request.get_json(silent=True) or {}
    model_name = data.get('model', 'gemini-pro')

    defaults = {"agents": 5, "days": 264, "sessions": 3, "stock_a_initial_price": 30.0, "stock_b_initial_price": 40.0}
    config = dict(defaults)
    try:
        for key in config:
            if key in data:
                config[key] = int(data[key]) if key in ("agents", "days", "sessions") else float(data[key])
    except (TypeError, ValueError):
        return jsonify({"error": "Simulation settings must be valid numbers."}), 400
    if not (1 <= config["agents"] <= 50 and 1 <= config["days"] <= 264 and 1 <= config["sessions"] <= 10
            and 0.01 <= config["stock_a_initial_price"] <= 1000000 and 0.01 <= config["stock_b_initial_price"] <= 1000000):
        return jsonify({"error": "Settings out of range: agents 1–50, days 1–264, sessions 1–10, prices 0.01–1,000,000."}), 400
    
    simulation_state["running"] = True
    simulation_state["paused"] = False
    simulation_state["current_day"] = 0
    simulation_state["current_session"] = 0
    simulation_state["price_history_a"] = []
    simulation_state["price_history_b"] = []
    simulation_state["events"] = []
    simulation_state["alerts"] = []
    simulation_state["human_investor"] = {"cash": 100000, "stock_a": 0, "stock_b": 0}
    simulation_state["stock_a_price"] = config["stock_a_initial_price"]
    simulation_state["stock_b_price"] = config["stock_b_initial_price"]
    simulation_state["agents"] = []
    simulation_state["run_record"] = {
        "id": uuid.uuid4().hex,
        "model": model_name,
        "config": config,
        "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": None,
        "day": 0,
        "session": 0,
        "prices_a": [],
        "prices_b": [],
        "portfolio_history": [],
        "initial_portfolios": {"human": 100000, "agents": {}},
        "events": [],
        "alerts": [],
        "agents": [],
    }
    last_alert_sent_at["A"] = 0
    last_alert_sent_at["B"] = 0
    
    thread = threading.Thread(target=simulation_loop, args=(model_name,))
    thread.daemon = True
    thread.start()
    persist_run_snapshot()
    
    return jsonify({"message": "Simulation started"})

@app.route('/api/pause', methods=['POST'])
def pause_simulation():
    simulation_state["paused"] = not simulation_state["paused"]
    persist_run_snapshot()
    return jsonify({"paused": simulation_state["paused"]})

@app.route('/api/stop', methods=['POST'])
def stop_simulation():
    simulation_state["running"] = False
    simulation_state["paused"] = False
    persist_run_snapshot()
    return jsonify({"message": "Simulation stopped"})

@app.route('/api/state', methods=['GET'])
def get_state():
    agents_data = []
    for agent in simulation_state["agents"]:
        agents_data.append({
            "order": agent.order,
            "character": agent.character,
            "cash": agent.cash,
            "stock_a": agent.stock_a_amount,
            "stock_b": agent.stock_b_amount,
            "total_value": agent.get_total_proper(
                simulation_state["stock_a_price"], 
                simulation_state["stock_b_price"]
            ),
            "is_bankrupt": agent.is_bankrupt
        })
    
    return jsonify({
        "running": simulation_state["running"],
        "paused": simulation_state["paused"],
        "day": simulation_state["current_day"],
        "session": simulation_state["current_session"],
        "stock_a_price": simulation_state["stock_a_price"],
        "stock_b_price": simulation_state["stock_b_price"],
        "price_history_a": simulation_state["price_history_a"],
        "price_history_b": simulation_state["price_history_b"],
        "agents": agents_data,
        "events": simulation_state["events"],
        "alerts": simulation_state["alerts"],
        "telegram": get_telegram_settings(),
        "human_investor": simulation_state["human_investor"],
        "run": ({"id": simulation_state["run_record"].get("id"),
                 "model": simulation_state["run_record"].get("model"),
                 "config": simulation_state["run_record"].get("config"),
                 "status": simulation_state["run_record"].get("status")}
                if simulation_state.get("run_record") else None)
    })

@app.route('/api/runs', methods=['GET'])
def get_runs():
    return jsonify(list_saved_runs())

@app.route('/api/runs/<run_id>', methods=['GET'])
def get_run(run_id):
    if not run_id.isalnum():
        return jsonify({"error": "Run not found."}), 404
    path = os.path.join(RUNS_DIR, f"{run_id}.json")
    try:
        with open(path, encoding="utf-8") as handle:
            return jsonify(json.load(handle))
    except (OSError, json.JSONDecodeError):
        return jsonify({"error": "Run not found."}), 404

@app.route('/api/runs/<run_id>/analytics', methods=['GET'])
def get_run_analytics(run_id):
    if not run_id.isalnum():
        return jsonify({"error": "Run not found."}), 404
    path = os.path.join(RUNS_DIR, f"{run_id}.json")
    try:
        with open(path, encoding="utf-8") as handle:
            run = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return jsonify({"error": "Run not found."}), 404
    return jsonify({"run_id": run_id, "analytics": build_run_analytics(run)})

@app.route('/api/runs/<run_id>/replay', methods=['GET'])
def replay_run_step(run_id):
    if not run_id.isalnum():
        return jsonify({"error": "Run not found."}), 404
    path = os.path.join(RUNS_DIR, f"{run_id}.json")
    try:
        with open(path, encoding="utf-8") as handle:
            run = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return jsonify({"error": "Run not found."}), 404
    points = run.get("portfolio_history", [])
    try:
        step = int(request.args.get("step", "0"))
    except ValueError:
        return jsonify({"error": "step must be a non-negative integer."}), 400
    if step < 0 or step >= len(points):
        return jsonify({"error": "Replay step is out of range.", "steps": len(points)}), 404
    point = points[step]
    matching_events = [event for event in run.get("events", []) if event.get("day") == point.get("day")]
    return jsonify({"run_id": run_id, "step": step, "total_steps": len(points), "snapshot": point, "events": matching_events})

@app.route('/api/runs/<run_id>/export', methods=['GET'])
def export_run(run_id):
    if not run_id.isalnum():
        return jsonify({"error": "Run not found."}), 404
    path = os.path.join(RUNS_DIR, f"{run_id}.json")
    try:
        with open(path, encoding="utf-8") as handle:
            run = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return jsonify({"error": "Run not found."}), 404
    fmt = request.args.get("format", "json").lower()
    if fmt == "json":
        return Response(json.dumps(run, indent=2), mimetype="application/json",
                        headers={"Content-Disposition": f"attachment; filename=stockagent-run-{run_id}.json"})
    if fmt == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["day", "session", "stock_a_price", "stock_b_price", "human_portfolio_value"])
        points = run.get("portfolio_history", [])
        if points:
            for point in points:
                writer.writerow([point.get("day"), point.get("session"), point.get("stock_a_price"),
                                 point.get("stock_b_price"), point.get("human", {}).get("total_value")])
        else:
            sessions = max(1, int(run.get("config", {}).get("sessions", 1)))
            for index, (price_a, price_b) in enumerate(zip(run.get("prices_a", []), run.get("prices_b", []))):
                writer.writerow([index // sessions + 1, index % sessions + 1, price_a, price_b, ""])
        return Response(output.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=stockagent-run-{run_id}.csv"})
    return jsonify({"error": "format must be json or csv."}), 400

@app.route('/api/telegram/status', methods=['GET'])
def telegram_status():
    return jsonify(get_telegram_settings())

@app.route('/api/telegram/config', methods=['POST'])
def telegram_config():
    data = request.json or {}
    settings = configure_telegram(
        chat_id=data.get("chat_id", ""),
        bot_token=data.get("bot_token", ""),
        drop_threshold_percent=data.get("drop_threshold_percent"),
    )
    if not settings["chat_id_configured"]:
        return jsonify({"error": "Telegram chat ID is required.", "telegram": settings}), 400
    if not settings["bot_token_configured"]:
        return jsonify({"error": "Telegram bot token is required.", "telegram": settings}), 400
    return jsonify({"message": "Telegram login saved.", "telegram": settings})

@app.route('/api/telegram/test', methods=['POST'])
def telegram_test():
    result = send_telegram_message("StockAgent Telegram test alert is working.")
    status = 200 if result["success"] else 400
    return jsonify(result), status

@app.route('/api/alerts/<alert_id>/resolve', methods=['POST'])
def resolve_alert(alert_id):
    data = request.json or {}
    resolution = data.get("resolution", "dismissed")
    for alert in simulation_state["alerts"]:
        if alert.get("id") == alert_id:
            alert["resolved"] = True
            alert["resolution"] = resolution
            return jsonify({"success": True, "alert": alert})
    return jsonify({"error": "Alert not found"}), 404

@app.route('/api/human/trade', methods=['POST'])
def human_trade():
    data = request.json
    action = data.get('action')  # 'buy' or 'sell'
    stock = data.get('stock')  # 'A' or 'B'
    amount = data.get('amount', 0)
    
    price = simulation_state["stock_a_price"] if stock == 'A' else simulation_state["stock_b_price"]
    
    if action == 'buy':
        cost = amount * price
        if simulation_state["human_investor"]["cash"] >= cost:
            simulation_state["human_investor"]["cash"] -= cost
            if stock == 'A':
                simulation_state["human_investor"]["stock_a"] += amount
            else:
                simulation_state["human_investor"]["stock_b"] += amount
            return jsonify({"success": True})
        return jsonify({"error": "Insufficient funds"}), 400
    
    elif action == 'sell':
        current_amount = simulation_state["human_investor"][f"stock_{stock.lower()}"]
        if current_amount >= amount:
            simulation_state["human_investor"]["cash"] += amount * price
            if stock == 'A':
                simulation_state["human_investor"]["stock_a"] -= amount
            else:
                simulation_state["human_investor"]["stock_b"] -= amount
            resolve_prediction_alerts_for_stock(stock, "sold")
            return jsonify({"success": True})
        return jsonify({"error": "Insufficient shares"}), 400
    
    return jsonify({"error": "Invalid action"}), 400

@app.route('/', methods=['GET'])
def frontend():
    return send_from_directory(app.root_path, 'index.html')

if __name__ == '__main__':
    port = int(os.getenv("PORT", "5000"))
    host = os.getenv("HOST", "0.0.0.0")
    debug = os.getenv("FLASK_DEBUG", "0") == "1"
    app.run(debug=debug, port=port, host=host, use_reloader=False)
