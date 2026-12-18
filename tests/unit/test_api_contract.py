"""Unit tests for PKP PLK API contract normalization and MockPlkApiClient fixtures."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from plk_monitor.api_contract import (
    ApiContractError,
    MockPlkApiClient,
    parse_data_version_response,
    parse_operations_response,
    parse_schedules_response,
    parse_statistics_response,
)
from plk_monitor.config import TrackedRouteConfig
from plk_monitor.models import TrainStatus


def test_parse_data_version_variants() -> None:
    # Full Swagger DataVersionResponse with 7-digit .NET timestamp
    dv = parse_data_version_response(
        {
            "dataVersion": "3b150a53-85ec-4e66-9eb6-41b8325f395c",
            "schedulesVersion": "sched-1",
            "operationsVersion": "ops-1",
            "timestamp": "2026-12-17T19:22:02.3780164Z",
        }
    )
    assert dv.data_version == "3b150a53-85ec-4e66-9eb6-41b8325f395c"
    assert dv.schedules_version == "sched-1"
    assert dv.operations_version == "ops-1"
    assert dv.generated_at == datetime(2026, 12, 17, 19, 22, 2, 378016, tzinfo=UTC)

    # Bare string and header fallback
    assert parse_data_version_response('"bare-guid-1"').data_version == "bare-guid-1"
    assert (
        parse_data_version_response({}, headers={"X-Data-Version": "hdr-guid-2"}).data_version
        == "hdr-guid-2"
    )

    with pytest.raises(ApiContractError):
        parse_data_version_response({})


def test_parse_operations_swagger_omitted_fields_and_shortened() -> None:
    routes = [
        TrackedRouteConfig(
            route_id="WAW-KRK-IC1300",
            train_number="IC 1300",
            carrier_code="IC",
            station_id="33506",
            station_name="Warszawa Zachodnia",
            schedule_id="2027",
            order_id="1",
        )
    ]

    # Live-style payload with omitted delays and omitted isCancelled/removedTrains
    live_payload = {
        "generatedAt": "2026-12-17T19:22:02.3780164Z",
        "dataVersion": "dv-live-1",
        "pagination": {"page": 1, "pageSize": 3, "hasNextPage": True},
        "trains": [
            {
                "scheduleId": 2027,
                "orderId": 699071039,
                "operatingDate": "2026-12-18",
                "trainStatus": "S",
                "stations": [
                    {
                        "stationId": 33506,
                        "plannedArrival": "2026-12-18T19:35:00",
                        "actualArrival": "2026-12-18T19:35:00",
                    },
                    {
                        "stationId": 35006,
                        "plannedArrival": "2026-12-18T19:30:00",
                    },
                ],
            }
        ],
        "stations": {"33506": "Warszawa Zachodnia", "35006": "Warszawa Srodmiescie WKD"},
    }
    page = parse_operations_response(
        live_payload,
        tracked_routes=routes,
        station_filter={"33506"},
    )
    assert page.data_version == "dv-live-1"
    assert page.has_next_page is True
    assert len(page.operations) == 1
    rec = page.operations[0]
    assert rec.train_number == "IC 1300"
    assert rec.station_name == "Warszawa Zachodnia"
    assert rec.arrival_delay_minutes == 0
    assert rec.departure_delay_minutes == 0
    assert rec.status == TrainStatus.SCHEDULED
    assert rec.is_cancelled is False

    # Shortened DTO + removedTrains objects
    short_payload = {
        "ts": "2026-12-17T19:25:00Z",
        "dv": "dv-short-2",
        "pg": {"p": 2, "hn": False},
        "tr": [
            {
                "sid": 53102,
                "oid": 99,
                "od": "2026-12-17",
                "s": "Q",
                "st": [{"id": 53000, "adm": 17, "ddm": 18, "cn": True}],
            }
        ],
        "rm": [{"sid": 100, "oid": 200, "od": "2026-12-17"}],
        "st": {"53000": "Poznan Glowny"},
    }
    short_page = parse_operations_response(short_payload)
    assert short_page.page == 2
    assert short_page.removed_trains == ["100:200:2026-12-17"]
    assert short_page.operations[0].status == TrainStatus.CANCELLED
    assert short_page.operations[0].is_cancelled is True
    assert short_page.operations[0].departure_delay_minutes == 18


def test_parse_statistics_swagger_and_legacy() -> None:
    stats = parse_statistics_response(
        {
            "generatedAt": "2026-12-17T23:15:00Z",
            "date": "2026-12-17T00:00:00",
            "totalTrains": 4200,
            "notStarted": 120,
            "inProgress": 270,
            "completed": 3780,
            "cancelled": 25,
            "partialCancelled": 5,
        }
    )
    assert stats is not None
    assert stats.operating_date == date(2026, 12, 17)
    assert stats.total_trains == 4200
    assert stats.cancelled_count == 30
    assert stats.completed_count == 3780
    assert stats.partial_cancelled_count == 5


async def test_mock_plk_api_client_reads_all_fixtures(project_root: Path) -> None:
    fixtures_dir = project_root / "fixtures"
    client = MockPlkApiClient(fixtures_dir, scenario="delayed")

    dv1 = await client.check_data_version()
    dv2 = await client.check_data_version()
    assert dv1.data_version != dv2.data_version

    ops = await client.fetch_operations(stations=["33506", "80416", "83501"])
    assert len(ops.operations) == 3
    assert ops.operations[0].arrival_delay_minutes == 22
    assert ops.operations[2].status == TrainStatus.CANCELLED
    assert ops.operations[2].is_cancelled is True

    empty_client = MockPlkApiClient(fixtures_dir, scenario="empty")
    empty_ops = await empty_client.fetch_operations(stations=["33506"], since=dv1.data_version)
    assert empty_ops.operations == []
    assert empty_ops.removed_trains == []

    stats = await client.fetch_daily_statistics(date(2026, 12, 17))
    assert stats is not None
    assert stats.total_trains == 4200
    assert stats.cancelled_count == 30


def test_parse_schedules_response_full_and_shortened() -> None:
    full_items = parse_schedules_response(
        {
            "routes": [
                {
                    "scheduleId": 2027,
                    "orderId": 964077040,
                    "name": "BIESZCZADY",
                    "carrierCode": "PR",
                    "nationalNumber": "30512",
                    "commercialCategorySymbol": "REG",
                    "stations": [{"stationId": 83501, "departureTrainNumber": "30512"}],
                },
                {
                    "scheduleId": 2027,
                    "orderId": 964077041,
                    "name": None,
                    "carrierCode": "KMŁ",
                    "nationalNumber": None,
                    "commercialCategorySymbol": "SKA3",
                    "stations": [{"stationId": 80416, "arrivalTrainNumber": "33402"}],
                },
            ]
        }
    )
    assert len(full_items) == 2
    assert full_items[0].train_number == "REG 30512"
    assert full_items[0].train_name == "BIESZCZADY"
    assert full_items[0].carrier_code == "PR"
    assert full_items[1].train_number == "SKA3 33402"
    assert full_items[1].carrier_code == "KMŁ"

    short_items = parse_schedules_response(
        {
            "rt": [
                {
                    "sid": 2027,
                    "oid": 555,
                    "nm": "KRAKUS",
                    "cc": "IC",
                    "nn": "3100",
                    "ccs": "IC",
                }
            ]
        }
    )
    assert len(short_items) == 1
    assert short_items[0].train_number == "IC 3100"
    assert short_items[0].train_name == "KRAKUS"
    assert short_items[0].carrier_code == "IC"


def test_parse_schedules_response_extracts_origin_and_destination_from_full_route() -> None:
    items = parse_schedules_response(
        {
            "dictionaries": {
                "stations": {
                    "80416": "Kraków Główny",
                    "80630": "Tarnów",
                    "83501": "Krosno",
                }
            },
            "routes": [
                {
                    "scheduleId": 2027,
                    "orderId": 9001,
                    "name": "BIESZCZADY",
                    "carrierCode": "PR",
                    "nationalNumber": "30512",
                    "commercialCategorySymbol": "REG",
                    "stations": [
                        {"orderNumber": 3, "stationId": 83501},
                        {"orderNumber": 1, "stationId": 80416},
                        {"orderNumber": 2, "stationId": 80630},
                    ],
                },
                {
                    "scheduleId": 2027,
                    "orderId": 9002,
                    "carrierCode": "IC",
                    "nationalNumber": "1612",
                    "commercialCategorySymbol": "EIC",
                    "stations": [
                        {"stationId": 33506, "stationName": "Warszawa Wschodnia"},
                        {"stationId": 70001, "stationName": "Wrocław Główny"},
                    ],
                },
            ],
        }
    )
    assert len(items) == 2
    assert items[0].origin_station == "Kraków Główny"
    assert items[0].destination_station == "Krosno"
    assert items[1].origin_station == "Warszawa Wschodnia"
    assert items[1].destination_station == "Wrocław Główny"


def test_parse_operations_handles_string_false_booleans_safely() -> None:
    payload = {
        "generatedAt": "2026-12-17T19:22:02Z",
        "dataVersion": "dv-bool-1",
        "pagination": {"page": 1, "hasNextPage": "false"},
        "trains": [
            {
                "scheduleId": 100,
                "orderId": 200,
                "operatingDate": "2026-12-17",
                "trainStatus": "P",
                "stations": [{"stationId": 33506, "isCancelled": "false"}],
            }
        ],
    }
    page = parse_operations_response(payload)
    assert page.has_next_page is False
    assert page.operations[0].is_cancelled is False
    assert page.operations[0].status == TrainStatus.RUNNING


async def test_mock_plk_api_client_shifts_timestamps_to_operating_date_and_reference_now(
    project_root: Path,
) -> None:
    fixtures_dir = project_root / "fixtures"
    ref_now = datetime(2026, 12, 20, 14, 0, 0)
    client = MockPlkApiClient(
        fixtures_dir,
        scenario="delayed",
        operating_date=date(2026, 12, 20),
        reference_now_local=ref_now,
    )
    ops = await client.fetch_operations(stations=["33506", "80416", "83501"])
    assert len(ops.operations) == 3
    first = ops.operations[0]
    assert first.operating_date == date(2026, 12, 20)
    assert first.planned_arrival_local is not None
    assert first.actual_arrival_local is not None
    # Anchor is 08:45 -> 08:30 planned becomes 13:45 (-15m), +22m actual becomes 14:07 (+7m)
    assert first.planned_arrival_local == datetime(2026, 12, 20, 13, 45, 0)
    assert first.actual_arrival_local == datetime(2026, 12, 20, 14, 7, 0)
