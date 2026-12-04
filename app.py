import os
import time as clock

if hasattr(clock, "tzset"):
    os.environ["TZ"] = "Africa/Cairo"
    clock.tzset()
    def bookings_tab(data):
            st.caption(f"App time: {datetime.now():%Y-%m-%d %H:%M}")
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import folium
import requests
import streamlit as st
from streamlit_folium import st_folium

from matching import book, cancel, match_trips, osrm_route, to_datetime

DATA_FILE = Path(__file__).with_name("data.json")


def load_data():
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    changed = False
    for trip in data["trips"]:
                if trip["date"] == "tomorrow" or (trip["trip_id"] in (1, 2, 3) and trip["date"] <= today):
            booked = [s for s in trip["route"] if s.get("passenger_id") not in (None, 150)]
            for stop in booked:
                trip["route"].remove(stop)
                trip["available_seats"] += stop["seats"]
            trip["date"] = tomorrow
            changed = True
    if changed:
        save_data(data)
    return data


def save_data(data):
    DATA_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def router(points):
    cache = st.session_state.setdefault("routes", {})
    key = json.dumps(points)
    if key not in cache:
        result = osrm_route(points)
        if result is None:
            return None
        cache[key] = result
    return cache[key]


def road_line(points):
    coordinates = ";".join(f"{lon},{lat}" for lat, lon in points)
    try:
        response = requests.get(
            f"https://router.project-osrm.org/route/v1/driving/{coordinates}",
            params={"overview": "full", "geometries": "geojson"},
            timeout=15,
        )
        response.raise_for_status()
        line = response.json()["routes"][0]["geometry"]["coordinates"]
        return [[lat, lon] for lon, lat in line]
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return points


def pick_location(label, places, key):
    method = st.radio(label, ["From list", "From map"], horizontal=True, key=f"{key}_method")
    if method == "From list":
        name = st.selectbox("Place", list(places), key=f"{key}_place")
        return places[name]
    saved = st.session_state.get(f"{key}_point")
    area = folium.Map(location=saved or [30.0300, 31.2200], zoom_start=13)
    marker = folium.FeatureGroup(name="selected")
    if saved:
        folium.Marker(saved).add_to(marker)
    output = st_folium(
        area, feature_group_to_add=marker, height=350, use_container_width=True,
        key=f"{key}_map", returned_objects=["last_clicked"],
    )
    clicked = output.get("last_clicked") if output else None
    if clicked:
        point = [clicked["lat"], clicked["lng"]]
        if point != saved:
            st.session_state[f"{key}_point"] = point
            st.rerun()
    if saved:
        st.caption(f"Selected: {saved[0]:.5f}, {saved[1]:.5f}")
    else:
        st.caption("Click on the map to select a location.")
    return saved


def passenger_has_booking(trips, passenger_id, day):
    return any(
        t["date"] == day and any(s.get("passenger_id") == passenger_id for s in t["route"])
        for t in trips
    )


def show_map(trip, candidate, pickup):
    route = [s["point"] for s in trip["route"]]
    route.insert(candidate["position"], pickup)
    area = folium.Map(location=pickup, zoom_start=13)
    folium.PolyLine(road_line(route), weight=5).add_to(area)
    folium.Marker(route[0], tooltip="Driver start", icon=folium.Icon(color="green")).add_to(area)
    folium.Marker(pickup, tooltip="Your pickup", icon=folium.Icon(color="red")).add_to(area)
    folium.Marker(route[-1], tooltip="University", icon=folium.Icon(color="blue")).add_to(area)
    area.fit_bounds(route)
    st_folium(area, height=400, use_container_width=True, key="result_map", returned_objects=[])


def find_tab(data):
    left, right = st.columns(2)
    passenger_id = left.number_input("Student ID", min_value=1, value=101, step=1)
    university = right.selectbox("University", list(data["universities"]))
    day = left.date_input("Date", date.today() + timedelta(days=1), min_value=date.today())
    seats = right.number_input("Seats", min_value=1, max_value=6, value=1, step=1)
    ready = left.time_input("Ready Time", time(7, 35), step=300)
    arrival = right.time_input("Arrival Time", time(8, 0), step=300)
    pickup = pick_location("Pickup Location", data["places"], "pickup")

    request = None
    if pickup:
        request = {
            "passenger_id": int(passenger_id), "university": university, "date": day.isoformat(),
            "ready_time": ready.strftime("%H:%M"), "arrival_time": arrival.strftime("%H:%M"),
            "seats": int(seats), "pickup": pickup,
        }

    if st.button("Find Rides", type="primary"):
        if request is None:
            st.error("Please select a pickup location.")
        else:
            with st.spinner("Calculating routes..."):
                result = match_trips(data["trips"], request, router, datetime.now())
            st.session_state["search"] = {"request": request, "result": result}

    search = st.session_state.get("search")
    if not search:
        return
    if search["request"] != request:
        st.info("Inputs changed. Click Find Rides again.")
        return
    result = search["result"]
    for error in result["errors"]:
        st.error(error)
    if result["errors"]:
        return

    st.subheader("Matched Trips")
    ranked = result["ranked"]
    if not ranked:
        st.warning("No suitable trips found.")
    else:
        if len(ranked) == 1:
            st.success("Only suitable trip")
        else:
            st.caption("Lower score is better.")
        st.dataframe(
            [
                {
                    "Rank": n, "Trip": c["trip_id"], "Pickup": f"{c['pickup_time']:%H:%M}",
                    "Arrival": f"{c['arrival']:%H:%M}", "Your Wait (min)": round(c["passenger_wait"], 1),
                    "Driver Wait (min)": round(c["driver_wait"], 1),
                    "Extra Time (min)": round(c["extra_time"], 1),
                    "Extra Distance (km)": round(c["extra_distance"], 2), "Score": c["score"],
                }
                for n, c in enumerate(ranked, 1)
            ],
            hide_index=True,
        )

    if result["rejected"]:
        st.subheader("Rejected Trips")
        st.dataframe(
            [{"Trip": r["trip_id"], "Reason": ", ".join(r["reasons"])} for r in result["rejected"]],
            hide_index=True,
        )

    if ranked:
        chosen = st.selectbox("Select a trip", [c["trip_id"] for c in ranked])
        candidate = next(c for c in ranked if c["trip_id"] == chosen)
        trip = next(t for t in data["trips"] if t["trip_id"] == chosen)
        show_map(trip, candidate, request["pickup"])
        if st.button("Book"):
            if passenger_has_booking(data["trips"], request["passenger_id"], request["date"]):
                st.error("You already have a booking on this date.")
            elif book(data["trips"], chosen, request, router, datetime.now()):
                save_data(data)
                del st.session_state["search"]
                st.session_state["message"] = f"Trip {chosen} booked."
                st.rerun()
            else:
                st.error("This trip can no longer be booked.")


def add_tab(data):
    left, right = st.columns(2)
    driver_id = left.number_input("Driver ID", min_value=1, value=204, step=1)
    university = right.selectbox("University", list(data["universities"]), key="add_university")
    day = left.date_input("Date", date.today() + timedelta(days=1), min_value=date.today(), key="add_date")
    seats = right.number_input("Available Seats", min_value=1, max_value=6, value=3, step=1)
    start = left.time_input("Start Time", time(7, 30), step=300)
    arrival = right.time_input("Arrival Time", time(8, 15), step=300, key="add_arrival")
    point = pick_location("Start Location", data["places"], "start")

    if st.button("Add Trip", type="primary"):
        start_text = start.strftime("%H:%M")
        if point is None:
            st.error("Please select a start location.")
        elif arrival <= start:
            st.error("Arrival time must be after start time.")
        elif to_datetime(day.isoformat(), start_text) <= datetime.now():
            st.error("Start time must be in the future.")
        elif any(t["driver_id"] == driver_id and t["date"] == day.isoformat()
                 and t["start_time"] == start_text for t in data["trips"]):
            st.error("This trip already exists.")
        else:
            trip_id = max((t["trip_id"] for t in data["trips"]), default=0) + 1
            data["trips"].append({
                "trip_id": trip_id, "driver_id": int(driver_id), "university": university,
                "date": day.isoformat(), "start_time": start_text,
                "arrival_time": arrival.strftime("%H:%M"), "available_seats": int(seats),
                "route": [{"point": point}, {"point": data["universities"][university]}],
            })
            save_data(data)
            st.session_state.pop("search", None)
            st.session_state["message"] = f"Trip {trip_id} added."
            st.rerun()


def bookings_tab(data):
    passenger_id = st.number_input("Student ID", min_value=1, value=101, step=1, key="bookings_id")
    found = False
    for trip in data["trips"]:
        for stop in trip["route"]:
            if stop.get("passenger_id") != passenger_id:
                continue
            found = True
            st.write(f"Trip {trip['trip_id']} | {trip['date']} | Pickup {stop['ready_time']} | Seats {stop['seats']}")
            if st.button("Cancel", key=f"cancel_{trip['trip_id']}"):
                if cancel(data["trips"], trip["trip_id"], passenger_id, datetime.now()):
                    save_data(data)
                    st.session_state.pop("search", None)
                    st.session_state["message"] = "Booking cancelled."
                    st.rerun()
                else:
                    st.error("Cancellation is closed (less than 30 minutes before pickup).")
    if not found:
        st.info("No bookings found.")


st.set_page_config(page_title="Mashwar Matching")
st.title("Mashwar Intelligent Matching")
message = st.session_state.pop("message", None)
if message:
    st.success(message)
data = load_data()
find, add, mine = st.tabs(["Find a Ride", "Add a Trip", "My Bookings"])
with find:
    find_tab(data)
with add:
    add_tab(data)
with mine:
    bookings_tab(data)
