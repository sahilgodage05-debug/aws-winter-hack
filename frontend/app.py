from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.lambda_handlers import (  # noqa: E402
    get_runtime_dependencies,
    run_health_check_cycle,
    simulate_dense_fog_delay,
)
from backend.risk_engine import MobilityMode, parse_iso_dt  # noqa: E402
from backend.storage import LocalJsonStorage  # noqa: E402

st.set_page_config(
    page_title="FogRail | Connection Risk & Alert Engine",
    page_icon="🚆",
    layout="wide",
)

STORE_PATH = ROOT_DIR / "data" / "local_store.json"


def fmt_time(iso_str: str) -> str:
    dt = parse_iso_dt(iso_str).astimezone()
    return dt.strftime("%H:%M (%d %b)")


def build_risk_gauge(risk_score: int, status: str, margin_minutes: int) -> go.Figure:
    bar_color = "#dc2626" if status == "AT RISK" else "#16a34a"
    fig = go.Figure(
        go.Indicator(
            mode="gauge+number+delta",
            value=risk_score,
            number={"suffix": "/100", "font": {"size": 36}},
            delta={"reference": 70, "increasing": {"color": "#dc2626"}, "decreasing": {"color": "#16a34a"}},
            title={
                "text": f"Connection Risk Gauge<br><span style='font-size:0.85em;color:{bar_color}'>"
                f"{status} (Margin: {margin_minutes:+d} min)</span>"
            },
            gauge={
                "axis": {"range": [0, 100], "tickwidth": 1},
                "bar": {"color": bar_color},
                "steps": [
                    {"range": [0, 35], "color": "#dcfce7"},
                    {"range": [35, 70], "color": "#fef3c7"},
                    {"range": [70, 100], "color": "#fee2e2"},
                ],
                "threshold": {
                    "line": {"color": "#991b1b", "width": 4},
                    "thickness": 0.75,
                    "value": 70,
                },
            },
        )
    )
    fig.update_layout(height=300, margin=dict(l=20, r=20, t=60, b=10))
    return fig


def main() -> None:
    st.title("🚆 FogRail: Fog-Resilient Train Connection Risk Engine")
    st.caption(
        "Dynamic Platform-Transfer Buffer • Patchy-Data Fog Uncertainty Engine • Instant SNS Alerts + Next-Train Finder"
    )

    with st.sidebar:
        st.header("⚙️ Runtime & AWS Mode")
        use_aws = st.toggle(
            "Use Live AWS (DynamoDB + SNS)",
            value=bool(os.environ.get("TRIPS_TABLE_NAME")),
            help="Requires TRIPS_TABLE_NAME, TRAIN_STATUS_TABLE_NAME, BACKUP_TRAINS_TABLE_NAME, and AWS credentials.",
        )

        storage, publisher = get_runtime_dependencies(
            use_aws=use_aws,
            store_path=str(STORE_PATH),
        )

        st.divider()
        st.subheader("🧪 Demo Controls")
        if not use_aws and isinstance(storage, LocalJsonStorage):
            if st.button("🔄 Reset Demo Data", use_container_width=True):
                storage.reset_with_seed()
                st.success("Reset local DynamoDB & SNS state to clean baseline.")
                st.rerun()

        if st.button("⏱️ Run EventBridge 5-Min Check", use_container_width=True):
            results = run_health_check_cycle(storage=storage, publisher=publisher)
            st.toast(f"Evaluated {len(results)} active trip(s).")
            st.rerun()

        st.divider()
        st.markdown(
            "**AWS Architecture:**\n"
            "- **DynamoDB:** Active Trips, Train Logs, Backups\n"
            "- **EventBridge:** 5-min periodic check\n"
            "- **Lambda:** Risk-scoring & matcher\n"
            "- **SNS:** Instant SAFE → AT RISK alerts"
        )

    train_statuses = storage.list_train_statuses()
    backup_trains = storage.list_backup_trains()
    trips = storage.list_trips()

    if not train_statuses or not backup_trains:
        st.error("No train data found. Click 'Reset Demo Data' in the sidebar.")
        return

    status_by_num = {str(s["train_number"]): s for s in train_statuses}
    backup_by_num = {str(b["train_number"]): b for b in backup_trains}

    tab_monitor, tab_telemetry, tab_aws = st.tabs(
        ["🚦 Live Connection Monitor", "📡 Train Telemetry & Schedules", "☁️ AWS Architecture & Deploy"]
    )

    with tab_monitor:
        entry_mode = st.radio(
            "Trip Entry Mode",
            options=["Quick Select (Seeded Corridor)", "Custom Train 1 & Train 2 Entry"],
            horizontal=True,
        )

        active_trip = trips[0] if trips else None
        mobility_labels = {
            MobilityMode.STANDARD.value: "Standard (Same PF = 3m | Foot-Over-Bridge = 8m)",
            MobilityMode.HEAVY_LUGGAGE_ELDERLY.value: "Heavy Luggage / Elderly Mode (15m)",
        }
        mob_keys = list(mobility_labels.keys())

        if entry_mode == "Quick Select (Seeded Corridor)":
            col1, col2, col3 = st.columns(3)
            t1_options = list(status_by_num.keys())
            t1_default_idx = (
                t1_options.index(str(active_trip["train1_number"]))
                if active_trip and str(active_trip["train1_number"]) in t1_options
                else 0
            )
            with col1:
                selected_t1 = st.selectbox(
                    "Train 1 (Incoming to Kanpur CNB)",
                    options=t1_options,
                    index=t1_default_idx,
                    format_func=lambda n: f"{n} — {status_by_num[n]['train_name']} (PF {status_by_num[n]['arrival_platform']})",
                )

            t2_options = list(backup_by_num.keys())
            t2_default_idx = (
                t2_options.index(str(active_trip["train2_number"]))
                if active_trip and str(active_trip["train2_number"]) in t2_options
                else 0
            )
            with col2:
                selected_t2 = st.selectbox(
                    "Train 2 (Connecting from Kanpur CNB)",
                    options=t2_options,
                    index=t2_default_idx,
                    format_func=lambda n: (
                        f"{n} — {backup_by_num[n]['train_name']} "
                        f"→ {backup_by_num[n]['destination_station']} (PF {backup_by_num[n]['platform']})"
                    ),
                )

            mob_default_idx = (
                mob_keys.index(active_trip["mobility_mode"])
                if active_trip and active_trip.get("mobility_mode") in mob_keys
                else 0
            )
            with col3:
                selected_mobility = st.selectbox(
                    "Passenger Mobility / Luggage Preference",
                    options=mob_keys,
                    index=mob_default_idx,
                    format_func=lambda k: mobility_labels[k],
                )

            t1_info = status_by_num[selected_t1]
            t2_info = backup_by_num[selected_t2]
            updated_trip = {
                "trip_id": active_trip["trip_id"] if active_trip else "TRIP-DEMO-001",
                "passenger_name": active_trip.get("passenger_name", "Aarav Sharma") if active_trip else "Aarav Sharma",
                "origin_station": "NDLS",
                "transfer_station": "CNB",
                "destination_station": t2_info["destination_station"],
                "train1_number": selected_t1,
                "train1_name": t1_info["train_name"],
                "train1_platform": t1_info["arrival_platform"],
                "train2_number": selected_t2,
                "train2_name": t2_info["train_name"],
                "train2_platform": t2_info["platform"],
                "train2_departure": t2_info["scheduled_departure"],
                "mobility_mode": selected_mobility,
                "status": active_trip.get("status", "SAFE") if active_trip else "SAFE",
            }
            storage.save_trip(updated_trip)
        else:
            with st.form("custom_trip_form"):
                c1, c2, c3, c4 = st.columns(4)
                custom_t1 = c1.text_input("Train 1 Number", value="12452")
                custom_t1_pf = c2.text_input("Train 1 Arrival PF", value="1")
                custom_t1_arr_mins = c3.number_input("Train 1 Arrives in (mins)", min_value=5, max_value=240, value=40)
                custom_t1_gps_age = c4.number_input("Last GPS Update (mins ago)", min_value=0, max_value=120, value=5)

                c5, c6, c7, c8 = st.columns(4)
                custom_t2 = c5.text_input("Train 2 Number", value="12420")
                custom_t2_pf = c6.text_input("Train 2 Departure PF", value="3")
                custom_t2_dep_mins = c7.number_input("Train 2 Departs in (mins)", min_value=10, max_value=300, value=60)
                custom_dest = c8.selectbox("Destination Station", options=["LKO", "BSB"], index=0)

                c9, c10 = st.columns(2)
                custom_mobility = c9.selectbox(
                    "Mobility / Luggage Mode",
                    options=mob_keys,
                    format_func=lambda k: mobility_labels[k],
                )
                custom_fog = c10.checkbox("Active Winter Fog on Corridor", value=False)

                submitted = st.form_submit_button("💾 Save Custom Trip", use_container_width=True)
                if submitted:
                    now = datetime.now(timezone.utc)
                    storage.save_train_status(
                        {
                            "train_number": custom_t1.strip(),
                            "train_name": f"Custom Express {custom_t1.strip()}",
                            "current_station": "EN-ROUTE",
                            "arrival_station": "CNB",
                            "arrival_platform": custom_t1_pf.strip(),
                            "scheduled_arrival": (now + timedelta(minutes=int(custom_t1_arr_mins))).isoformat(),
                            "predicted_arrival": (now + timedelta(minutes=int(custom_t1_arr_mins))).isoformat(),
                            "delay_minutes": 0,
                            "fog_active": custom_fog,
                            "last_gps_update": (now - timedelta(minutes=int(custom_t1_gps_age))).isoformat(),
                            "status_note": "Custom trip telemetry",
                        }
                    )
                    updated_trip = {
                        "trip_id": "TRIP-DEMO-001",
                        "passenger_name": "Custom Passenger",
                        "origin_station": "NDLS",
                        "transfer_station": "CNB",
                        "destination_station": custom_dest,
                        "train1_number": custom_t1.strip(),
                        "train1_name": f"Custom Express {custom_t1.strip()}",
                        "train1_platform": custom_t1_pf.strip(),
                        "train2_number": custom_t2.strip(),
                        "train2_name": f"Connecting Express {custom_t2.strip()}",
                        "train2_platform": custom_t2_pf.strip(),
                        "train2_departure": (now + timedelta(minutes=int(custom_t2_dep_mins))).isoformat(),
                        "mobility_mode": custom_mobility,
                        "status": "SAFE",
                    }
                    storage.save_trip(updated_trip)
                    st.success("Custom trip saved and evaluated!")
                    st.rerun()

            updated_trip = storage.get_trip("TRIP-DEMO-001") or trips[0]
            selected_t1 = str(updated_trip["train1_number"])
            t1_info = storage.get_train_status(selected_t1) or train_statuses[0]

        # --- Live Simulation Trigger ---
        st.subheader("2️⃣ Live Fog & Telemetry Simulation")
        sim_col1, sim_col2, sim_col3 = st.columns([1.4, 1, 1])
        with sim_col1:
            delay_add = st.slider("Added Fog Delay (mins)", min_value=5, max_value=45, value=18, step=1)
        with sim_col2:
            gps_stale = st.slider("GPS Stale Duration (mins)", min_value=10, max_value=60, value=38, step=2)
        with sim_col3:
            st.write("")
            st.write("")
            if st.button("🌫️ Simulate Dense Fog Delay", type="primary", use_container_width=True):
                outcome = simulate_dense_fog_delay(
                    storage=storage,
                    publisher=publisher,
                    train_number=selected_t1,
                    delay_increase_minutes=delay_add,
                    gps_stale_minutes=gps_stale,
                    trip_id=updated_trip["trip_id"],
                )
                eval_res = outcome["evaluations"][0]
                if eval_res.get("sns_alert_sent"):
                    st.error("🚨 Trip shifted SAFE → AT RISK! Instant SNS Alert dispatched.")
                else:
                    st.warning(f"Fog simulated. Current status: {eval_res['status']}")

        evaluations = run_health_check_cycle(
            storage=storage,
            publisher=publisher,
            trip_id=updated_trip["trip_id"],
            now=datetime.now(timezone.utc),
        )
        current_eval = evaluations[0]
        t1_live = storage.get_train_status(selected_t1) or t1_info

        # --- Risk Gauge & Buffer Breakdown ---
        st.subheader("3️⃣ Real-Time Connection Risk Assessment")
        gauge_col, detail_col = st.columns([1.1, 1.4])

        with gauge_col:
            st.plotly_chart(
                build_risk_gauge(
                    risk_score=current_eval["risk_score"],
                    status=current_eval["status"],
                    margin_minutes=current_eval["margin_minutes"],
                ),
                use_container_width=True,
            )

        with detail_col:
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Status", current_eval["status"])
            m2.metric("Platform Buffer", f"+{current_eval['platform_buffer_minutes']}m", current_eval["transfer_type"])
            m3.metric(
                "Fog GPS Penalty",
                f"+{current_eval['fog_uncertainty_buffer_minutes']}m",
                f"GPS age: {current_eval['gps_age_minutes']}m",
            )
            m4.metric("Net Margin", f"{current_eval['margin_minutes']}m")

            st.markdown(
                f"""
                **Live Telemetry ({selected_t1} — {t1_live['train_name']}):**
                - **Fog Active:** `{'YES' if t1_live['fog_active'] else 'NO'}` | **Note:** {t1_live.get('status_note', 'N/A')}
                - **Train 1 Predicted Arrival (CNB PF {t1_live['arrival_platform']}):** `{fmt_time(current_eval['train1_predicted_arrival'])}`
                - **Train 2 Departure (CNB PF {updated_trip['train2_platform']}):** `{fmt_time(current_eval['train2_departure'])}`
                - **Total Required Transfer + Fog Buffer:** `{current_eval['total_transfer_buffer_minutes']} mins`
                """
            )

            if current_eval["status"] == "AT RISK":
                st.error(
                    f"AT RISK: Train 2 departs {abs(current_eval['margin_minutes'])} mins before passenger can safely board!"
                )
            else:
                st.success(
                    f"SAFE: Passenger has +{current_eval['margin_minutes']} mins cushion after all buffers."
                )

        if current_eval["status"] == "AT RISK":
            st.subheader("4️⃣ Next 2 Available Connecting Trains (Auto-Matched)")
            next_trains = current_eval.get("next_connecting_trains", [])
            if next_trains:
                df_next = pd.DataFrame(
                    [
                        {
                            "Train No": t["train_number"],
                            "Train Name": t["train_name"],
                            "From → To": f"{t['origin_station']} → {t['destination_station']}",
                            "Platform": f"PF {t['platform']}",
                            "Departure": fmt_time(t["scheduled_departure"]),
                            "Arrival": fmt_time(t["scheduled_arrival"]),
                        }
                        for t in next_trains
                    ]
                )
                st.dataframe(df_next, use_container_width=True, hide_index=True)
            else:
                st.warning("No later connecting trains found on this corridor today.")

        st.subheader("5️⃣ Amazon SNS Alert Dispatch Log")
        alerts = storage.list_alerts()
        if alerts:
            for alert in alerts[:5]:
                with st.expander(
                    f"📩 {alert['subject']} — [{alert['delivery_mode']}] @ {fmt_time(alert['published_at'])}",
                    expanded=True,
                ):
                    st.code(alert["message"], language="text")
        else:
            st.info(
                "No SNS alerts fired yet. Click 'Simulate Dense Fog Delay' above to trigger a live SAFE → AT RISK alert."
            )

    with tab_telemetry:
        st.subheader("📡 Live Incoming Train Telemetry (DynamoDB: FogRail-TrainStatusLogs)")
        df_status = pd.DataFrame(storage.list_train_statuses())
        if not df_status.empty:
            st.dataframe(df_status, use_container_width=True, hide_index=True)

        st.subheader("🚉 Backup Connecting Trains (DynamoDB: FogRail-BackupTrains)")
        df_backup = pd.DataFrame(storage.list_backup_trains())
        if not df_backup.empty:
            st.dataframe(df_backup, use_container_width=True, hide_index=True)

    with tab_aws:
        st.subheader("☁️ Serverless AWS Architecture")
        st.markdown(
            """
            ```
            [EventBridge: rate(5 minutes)] ──┐
                                             ├──▶ [AWS Lambda: FogRail-HealthCheck]
            [Dashboard / API: Manual Check] ─┘           │
                                                         ├──▶ Read/Write [DynamoDB: ActiveTrips, TrainStatusLogs, BackupTrains]
                                                         │
            [Dashboard: Simulate Dense Fog] ─────▶ [AWS Lambda: FogRail-SimulateFog]
                                                         │
                                                         ▼ (On SAFE -> AT RISK)
                                                  [Amazon SNS: FogRail-ConnectionAlerts] ──▶ Email / SMS / Push
            ```
            """
        )
        st.subheader("🚀 One-Command Pure-Python AWS Deployment (No SAM/AWS CLI Needed)")
        st.code(
            "python -m backend.deploy_aws --region ap-south-1 --email your-email@example.com",
            language="powershell",
        )
        st.caption("Uses your local AWS credentials (`~/.aws/credentials` or env vars) via `boto3`.")


if __name__ == "__main__":
    main()
