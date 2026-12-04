from datetime import datetime
from matching import match_trips, book, cancel


def router_with(minutes):
    def router(points):
        return {"distance_km": 5.0 * (len(points) - 1), "leg_minutes": [minutes] * (len(points) - 1)}
    return router


def make_trip(**changes):
    trip = {
        "trip_id": 1, "driver_id": 201, "university": "SHA", "date": "2026-12-08",
        "start_time": "07:30", "arrival_time": "08:30", "available_seats": 2,
        "route": [{"point": [30.01, 31.20]}, {"point": [30.04, 31.23]}],
    }
    trip.update(changes)
    return trip


def make_request(**changes):
    request = {
        "passenger_id": 101, "university": "SHA", "date": "2026-12-08",
        "ready_time": "07:40", "arrival_time": "08:30", "seats": 1, "pickup": [30.03, 31.22],
    }
    request.update(changes)
    return request


def reasons(trip, request, minutes=10):
    return " | ".join(match_trips([trip], request, router_with(minutes))["rejected"][0]["reasons"])


def test_valid_trip():
    result = match_trips([make_trip()], make_request(), router_with(10))
    assert len(result["ranked"]) == 1


def test_driver_extra_time():
    assert "extra time" in reasons(make_trip(), make_request(ready_time="07:50"), 20)


def test_late_arrival():
    assert "latest allowed" in reasons(make_trip(), make_request(arrival_time="07:55"))


def test_passenger_waits_too_long():
    assert "waits" in reasons(make_trip(), make_request(ready_time="07:20"))


def test_driver_too_early():
    assert "early" in reasons(make_trip(), make_request(ready_time="07:55"))


def test_exact_limits_accepted():
    def router(points):
        legs = [10] if len(points) == 2 else [10, 5]
        return {"distance_km": sum(legs), "leg_minutes": legs}
    for ready in ["07:33", "07:48"]:
        assert match_trips([make_trip()], make_request(ready_time=ready), router)["ranked"]


def test_basic_filters():
    assert "seats" in reasons(make_trip(), make_request(seats=3))
    assert "university" in reasons(make_trip(), make_request(university="Other"))
    assert "date" in reasons(make_trip(), make_request(date="2026-12-09"))


def test_existing_passenger_delayed():
    route = [
        {"point": [30.01, 31.20]},
        {"point": [30.02, 31.21], "passenger_id": 150, "ready_time": "07:43", "seats": 1},
        {"point": [30.04, 31.23]},
    ]
    result = match_trips([make_trip(route=route)], make_request(ready_time="07:55"), router_with(10))
    assert result["ranked"][0]["position"] == 2
    assert "Passenger 150 delayed" in reasons(make_trip(route=route), make_request(ready_time="07:40"))


def test_routing_failure():
    result = match_trips([make_trip()], make_request(), lambda points: None)
    assert result["rejected"][0]["reasons"] == ["Could not calculate distance"]


def test_ranking():
    def router(points):
        far = [30.09, 31.29] in points
        extra = len(points) == 3
        leg = (9 if far else 7) if extra else 10
        return {"distance_km": leg * (len(points) - 1), "leg_minutes": [leg] * (len(points) - 1)}
    far_trip = make_trip(trip_id=2, route=[{"point": [30.09, 31.29]}, {"point": [30.04, 31.23]}])
    result = match_trips([far_trip, make_trip()], make_request(ready_time="07:42"), router)
    assert [c["trip_id"] for c in result["ranked"]] == [1, 2]


def test_invalid_input_and_no_trips():
    assert match_trips([make_trip()], make_request(seats=0), router_with(10))["errors"]
    assert match_trips([make_trip()], make_request(pickup=[200, 31]), router_with(10))["errors"]
    assert match_trips([], make_request(), router_with(10))["ranked"] == []


def test_booking_and_cancellation():
    trips = [make_trip()]
    assert book(trips, 1, make_request(), router_with(10))
    assert trips[0]["available_seats"] == 1
    assert not cancel(trips, 1, 101, datetime(2026, 12, 8, 7, 20))
    assert cancel(trips, 1, 101, datetime(2026, 12, 8, 7, 0))
    assert trips[0]["available_seats"] == 2


def test_invalid_trip_data():
    bad = make_trip(route=[{"point": [300, 31.20]}, {"point": [30.04, 31.23]}])
    assert reasons(bad, make_request()) == "Invalid trip data"


def test_booked_arrival_protected():
    route = [
        {"point": [30.01, 31.20]},
        {"point": [30.02, 31.21], "passenger_id": 150, "ready_time": "07:43", "arrival_time": "08:05", "seats": 1},
        {"point": [30.04, 31.23]},
    ]
    assert "latest allowed 08:00" in reasons(make_trip(route=route), make_request(ready_time="07:55"))
