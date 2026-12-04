from datetime import datetime, timedelta
import requests

CONFIG = {
    "time_weight": 0.60,
    "distance_weight": 0.40,
    "arrival_buffer_minutes": 5,
    "traffic_multiplier": 1.3,
    "pickup_service_minutes": 2,
    "max_passenger_wait_minutes": 10,
    "max_driver_wait_minutes": 5,
    "max_existing_delay_minutes": 5,
    "max_driver_extra_minutes": 15,
    "cancellation_deadline_minutes": 30,
}


def to_datetime(date_text, time_text):
    return datetime.strptime(f"{date_text} {time_text}", "%Y-%m-%d %H:%M")


def minutes_between(later, earlier):
    return (later - earlier).total_seconds() / 60


def osrm_route(points):
    coordinates = ";".join(f"{lon},{lat}" for lat, lon in points)
    url = f"https://router.project-osrm.org/route/v1/driving/{coordinates}"
    try:
        response = requests.get(url, params={"overview": "false"}, timeout=15)
        response.raise_for_status()
        data = response.json()
        if data.get("code") != "Ok":
            return None
        route = data["routes"][0]
        legs = [leg["duration"] / 60 for leg in route["legs"]]
        distance = route["distance"] / 1000
        if len(legs) != len(points) - 1 or distance < 0 or any(m < 0 for m in legs):
            return None
        return {"distance_km": distance, "leg_minutes": legs}
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def valid_point(point):
    try:
        lat, lon = point
        return -90 <= lat <= 90 and -180 <= lon <= 180
    except (TypeError, ValueError):
        return False


def validate_trip(trip):
    try:
        trip["trip_id"], trip["driver_id"], trip["university"]
        start = to_datetime(trip["date"], trip["start_time"])
        if to_datetime(trip["date"], trip["arrival_time"]) <= start:
            return False
        if not isinstance(trip["available_seats"], int) or trip["available_seats"] < 0:
            return False
        if len(trip["route"]) < 2:
            return False
        for stop in trip["route"]:
            if not valid_point(stop["point"]):
                return False
            if "passenger_id" in stop:
                to_datetime(trip["date"], stop["ready_time"])
                if not isinstance(stop["seats"], int) or stop["seats"] < 1:
                    return False
            if "arrival_time" in stop:
                to_datetime(trip["date"], stop["arrival_time"])
        return True
    except (KeyError, TypeError, ValueError):
        return False


def validate_request(request):
    errors = []
    try:
        lat, lon = request["pickup"]
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            errors.append("Invalid pickup coordinates")
    except (KeyError, TypeError, ValueError):
        errors.append("Invalid pickup coordinates")
    if not isinstance(request.get("seats"), int) or request["seats"] < 1:
        errors.append("Seats must be at least 1")
    if not request.get("university"):
        errors.append("University is required")
    try:
        ready = to_datetime(request["date"], request["ready_time"])
        arrival = to_datetime(request["date"], request["arrival_time"])
        if arrival <= ready:
            errors.append("Arrival time must be after ready time")
    except (KeyError, ValueError):
        errors.append("Invalid date or time")
    return errors


def simulate(trip, route, legs):
    clock = to_datetime(trip["date"], trip["start_time"])
    pickups = {}
    for index in range(len(route)):
        if index > 0:
            clock += timedelta(minutes=legs[index - 1] * CONFIG["traffic_multiplier"])
        stop = route[index]
        if "passenger_id" in stop:
            reached = clock
            clock = max(clock, to_datetime(trip["date"], stop["ready_time"]))
            pickups[stop["passenger_id"]] = {"reached": reached, "pickup": clock}
            clock += timedelta(minutes=CONFIG["pickup_service_minutes"])
    return clock, pickups


def basic_rejection(trip, request, now):
    if trip["university"] != request["university"]:
        return "Different university"
    if trip["date"] != request["date"]:
        return "Different date"
    if trip["driver_id"] == request["passenger_id"]:
        return "Driver cannot join own trip"
    if any(s.get("passenger_id") == request["passenger_id"] for s in trip["route"]):
        return "Passenger already booked"
    if trip["available_seats"] < request["seats"]:
        return "Not enough seats"
    if now and to_datetime(trip["date"], trip["start_time"]) <= now:
        return "Trip already started"
    return None


def check_position(trip, request, position, base, base_end, router):
    new_stop = {
        "point": list(request["pickup"]),
        "passenger_id": request["passenger_id"],
        "ready_time": request["ready_time"],
        "seats": request["seats"],
    }
    route = trip["route"][:position] + [new_stop] + trip["route"][position:]
    result = router([s["point"] for s in route])
    if result is None:
        return None
    end, pickups = simulate(trip, route, result["leg_minutes"])
    mine = pickups[request["passenger_id"]]
    ready = to_datetime(request["date"], request["ready_time"])
    early = max(minutes_between(ready, mine["reached"]), 0)
    wait = max(minutes_between(mine["reached"], ready), 0)
    arrivals = [trip["arrival_time"], request["arrival_time"]]
    arrivals += [s["arrival_time"] for s in trip["route"] if "arrival_time" in s]
    deadline = min(to_datetime(trip["date"], a) for a in arrivals) - timedelta(minutes=CONFIG["arrival_buffer_minutes"])
    extra_time = max(minutes_between(end, base_end), 0)
    reasons = []
    if wait > CONFIG["max_passenger_wait_minutes"]:
        reasons.append(f"Passenger waits {wait:.1f} min")
    if early > CONFIG["max_driver_wait_minutes"]:
        reasons.append(f"Driver arrives {early:.1f} min early")
    if end > deadline:
        reasons.append(f"Arrives {end:%H:%M}, latest allowed {deadline:%H:%M}")
    if extra_time > CONFIG["max_driver_extra_minutes"]:
        reasons.append(f"Driver extra time {extra_time:.1f} min")
    for stop in trip["route"]:
        if "passenger_id" in stop:
            promised = to_datetime(trip["date"], stop["ready_time"])
            delay = minutes_between(pickups[stop["passenger_id"]]["reached"], promised)
            if delay > CONFIG["max_existing_delay_minutes"]:
                reasons.append(f"Passenger {stop['passenger_id']} delayed {delay:.1f} min")
    return {
        "trip_id": trip["trip_id"],
        "position": position,
        "reasons": reasons,
        "extra_time": extra_time,
        "extra_distance": max(result["distance_km"] - base["distance_km"], 0),
        "pickup_time": mine["pickup"],
        "passenger_wait": wait,
        "driver_wait": early,
        "arrival": end,
    }


def min_max(values):
    low, high = min(values), max(values)
    if high == low:
        return [0.0] * len(values)
    return [(v - low) / (high - low) for v in values]


def match_trips(trips, request, router=osrm_route, now=None):
    errors = validate_request(request)
    if errors:
        return {"errors": errors, "ranked": [], "rejected": []}
    candidates, rejected = [], []
    for trip in trips:
        if not validate_trip(trip):
            rejected.append({"trip_id": trip.get("trip_id"), "reasons": ["Invalid trip data"]})
            continue
        reason = basic_rejection(trip, request, now)
        if reason:
            rejected.append({"trip_id": trip["trip_id"], "reasons": [reason]})
            continue
        base = router([s["point"] for s in trip["route"]])
        if base is None:
            rejected.append({"trip_id": trip["trip_id"], "reasons": ["Could not calculate distance"]})
            continue
        base_end, _ = simulate(trip, trip["route"], base["leg_minutes"])
        options = [
            check_position(trip, request, p, base, base_end, router)
            for p in range(1, len(trip["route"]))
        ]
        options = [o for o in options if o]
        valid = [o for o in options if not o["reasons"]]
        if valid:
            candidates.extend(valid)
        elif options:
            closest = min(options, key=lambda o: (len(o["reasons"]), o["extra_time"]))
            rejected.append({"trip_id": trip["trip_id"], "reasons": closest["reasons"]})
        else:
            rejected.append({"trip_id": trip["trip_id"], "reasons": ["Could not calculate distance"]})
    if not candidates:
        return {"errors": [], "ranked": [], "rejected": rejected}
    times = min_max([c["extra_time"] for c in candidates])
    distances = min_max([c["extra_distance"] for c in candidates])
    for candidate, t, d in zip(candidates, times, distances):
        candidate["score"] = round(t * CONFIG["time_weight"] + d * CONFIG["distance_weight"], 3)
    best = {}
    for c in sorted(candidates, key=lambda c: (c["score"], c["extra_time"])):
        best.setdefault(c["trip_id"], c)
    return {"errors": [], "ranked": list(best.values()), "rejected": rejected}


def book(trips, trip_id, request, router=osrm_route, now=None):
    trip = next(t for t in trips if t["trip_id"] == trip_id)
    result = match_trips([trip], request, router, now)
    if not result["ranked"]:
        return False
    chosen = result["ranked"][0]
    trip["route"].insert(chosen["position"], {
        "point": list(request["pickup"]),
        "passenger_id": request["passenger_id"],
        "ready_time": chosen["pickup_time"].strftime("%H:%M"),
        "seats": request["seats"],
        "arrival_time": request["arrival_time"],
    })
    trip["available_seats"] -= request["seats"]
    return True


def cancel(trips, trip_id, passenger_id, now):
    trip = next(t for t in trips if t["trip_id"] == trip_id)
    stop = next((s for s in trip["route"] if s.get("passenger_id") == passenger_id), None)
    if stop is None:
        return False
    pickup = to_datetime(trip["date"], stop["ready_time"])
    if minutes_between(pickup, now) < CONFIG["cancellation_deadline_minutes"]:
        return False
    trip["route"].remove(stop)
    trip["available_seats"] += stop["seats"]
    return True
