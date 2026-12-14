import asyncio
import csv
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from sggw_zaawansowany_python_projekt import project as pw


class TestProject:
    """Testy na własnych danych - niezależne od plików w katalogu "data"."""

    MARKET_ROW = {
        "Auction Date": "Wed Sep 03, 3:30pm CEDT / CEST",
        "New Inventory Time": "Wed Sep 03, 8:05am CEDT / CEST",
        "Branch Name": "Test Branch",
        "Region": "East",
        "Stock Number": "10000001",
        "Lane": "A",
        "Run": "1",
        "Aisle": "B",
        "Stall": "2",
        "Current Bid": "$1,450 USD",
        "ACV": "$6,400 USD",
        "Seller": "Test Insurance",
        "Seller Type": "Insurance",
        "Title/Sale Document": "Salvage",
        "Public": "YES",
        "Timed Auction": "NO",
        "Offsite": "NO",
        "Market": "IAA United States",
        "Vin#": "TESTVIN0000000001",
        "Year": "2016",
        "Make": "ACURA",
        "Model": "ILX",
        "Series Name": "PREMIUM",
        "Vehicle Type": "Automobiles",
        "Vehicle Subtype": "",
        "Body Style": "Sedan",
        "Odometer": "140,327 mi",
        "ODO Status": "",
        "Engine": "2.4L I-4",
        "Cylinders": "4 Cyl",
        "Fuel Type": "Gasoline",
        "Transmission Type": "Automatic",
        "Drive Line Type": "Front Wheel Drive",
        "Exterior Color": "Black",
        "Interior Color": "Black",
        "Country of Origin": "United States",
        "Primary Damage": "Hail",
        "Secondary Damage": "Front End",
        "Loss Type": "Other",
        "Start Code": "Run & Drive",
        "Air Bags": "Intact Airbags",
        "Key": "Key Available",
    }

    COUNTRY_ROW = {
        **{name: value for name, value in MARKET_ROW.items() if name != "Market"},
        "Country": "United States",
        "Auction Date": "Mon Mar 04, 8:30am CST",
        "New Inventory Time": "Mon Mar 04, 12:49am CST",
    }

    @pytest.mark.parametrize(("text", "expected"), [("$1,450 USD", 1450.0), ("$500 USD", 500.0), ("", None)])
    def test_money_parsing(self, text: str, expected: float | None) -> None:
        assert TypeAdapter(pw.Money).validate_python(text) == expected

    @pytest.mark.parametrize(("adapter", "text", "expected"),
                             [(pw.Miles, "140,327 mi", 140327), (pw.Cylinders, "4 Cyl", 4), (pw.Cylinders, "All Others", None)])
    def test_number_parsing(self, adapter: object, text: str, expected: int | None) -> None:
        assert TypeAdapter(adapter).validate_python(text) == expected

    def test_year_from_filename(self) -> None:
        assert pw.year_from_filename(Path("Sales_List_09032025 (17).csv")) == 2025
        with pytest.raises(ValueError):
            pw.year_from_filename(Path("dane.csv"))

    def test_parser_builds_typed_auction_and_vehicle(self) -> None:
        record = pw.RecordParser().parse([self.MARKET_ROW], 2025)[0]
        auction, vehicle = record.auction, record.vehicle
        assert auction.auction_date == datetime(2025, 9, 3, 15, 30)  # strefa "CEDT / CEST" pominięta
        assert (auction.region, auction.seller_type, auction.current_bid, auction.public) == (pw.Region.EAST, pw.SellerType.INSURANCE, 1450.0, True)
        assert auction.market == "IAA United States"
        assert (vehicle.year, vehicle.make, vehicle.odometer, vehicle.cylinders) == (2016, "ACURA", 140327, 4)
        assert (vehicle.fuel_type, vehicle.drive_line, vehicle.vehicle_subtype) == (pw.FuelType.GASOLINE, pw.DriveLine.FWD, None)

    def test_parser_handles_country_column_variant(self) -> None:
        record = pw.RecordParser().parse([self.COUNTRY_ROW], 2024)[0]
        assert (record.auction.market, record.auction.auction_date) == ("United States", datetime(2024, 3, 4, 8, 30))

    def test_time_without_minutes(self) -> None:
        row = {**self.MARKET_ROW, "New Inventory Time": "Tue Dec 09, 1am CST"}
        assert pw.RecordParser().parse([row], 2025)[0].auction.inventory_time == datetime(2025, 12, 9, 1, 0)

    def test_invalid_enum_value_raises(self) -> None:
        with pytest.raises(ValidationError):
            pw.RecordParser().parse([{**self.MARKET_ROW, "Region": "Mars"}], 2025)

    def test_loader_reads_files_concurrently(self, tmp_path: Path) -> None:
        """Wczytanie kilku plików CSV naraz; rok aukcji brany z nazwy każdego pliku (2024 i 2025)."""
        rows = [self.MARKET_ROW] * 3
        paths = [tmp_path / f"Sales_List_0903202{i} (1).csv" for i in (4, 5)]
        for path in paths:
            with path.open("w", encoding="utf-8", newline="") as file:
                (writer := csv.DictWriter(file, fieldnames=[*rows[0]])).writeheader()
                writer.writerows(rows)
        repository = asyncio.run(pw.AuctionLoader(pw.CsvRowSource(), pw.RecordParser(), pw.RecordRepository()).load(paths))
        assert len(repository) == 6
        assert {r.auction.auction_date.year for r in repository} == {2024, 2025}
