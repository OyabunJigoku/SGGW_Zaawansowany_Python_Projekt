"""Przetwarzanie list sprzedażowych aukcji samochodowych IAA (USA) z plików CSV."""
import asyncio
import csv
import re
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Protocol

from pydantic import AliasChoices, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationInfo, field_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass

class Region(StrEnum):
    EAST, WEST, CENTRAL = "East", "West", "Central"

class SellerType(StrEnum):
    INSURANCE, NON_INSURANCE = "Insurance", "Non-Insurance"

class FuelType(StrEnum):
    GASOLINE, DIESEL, HYBRID, ELECTRIC, FLEXIBLE, OTHER = "Gasoline", "Diesel", "Hybrid", "Electric", "Flexible Fuel", "Other"

class Transmission(StrEnum):
    AUTOMATIC, MANUAL, UNKNOWN = "Automatic", "Manual", "Unknown"

class DriveLine(StrEnum):
    FWD, RWD, AWD, FOUR_WD, FOUR_X_TWO = "Front Wheel Drive", "Rear Wheel Drive", "All-Wheel Drive", "Four Wheel Drive", "4X2 Drive"

class LossType(StrEnum):
    COLLISION, WATER, FIRE, THEFT, OTHER = "Collision", "Water", "Fire", "Theft", "Other"

class StartCode(StrEnum):
    RUN_AND_DRIVE, STARTS, STATIONARY = "Run & Drive", "Starts", "Stationary"

def _number(value: Any) -> Any:
    """'$1,450 USD' -> '1450', '140,327 mi' -> '140327', '4 Cyl' -> '4', 'All Others' -> None."""
    return (re.sub(r"[^\d.]", "", value) or None) if isinstance(value, str) else value

Money = Annotated[float | None, BeforeValidator(_number)]
Miles = Annotated[int | None, BeforeValidator(_number)]
Cylinders = Annotated[int | None, BeforeValidator(_number)]
Text = str | None
DATE_FORMAT = "%Y %a %b %d %I:%M%p"


def col(*names: str) -> Any:
    """Pole dataclassy powiązane z kolumną (kolumnami) CSV."""
    return Field(validation_alias=AliasChoices(*names))


class CsvModel:
    """Wspólna walidacja dla modeli budowanych z wierszy CSV."""

    @field_validator("*", mode="before")
    @classmethod
    def blank_to_none(cls, value: Any) -> Any:
        return (value.strip() or None) if isinstance(value, str) else value


CONFIG = ConfigDict(validate_by_name=True, validate_by_alias=True)


@pydantic_dataclass(frozen=True, config=CONFIG)
class Auction(CsvModel):
    auction_date: datetime = col("Auction Date")
    inventory_time: datetime = col("New Inventory Time")
    branch: str = col("Branch Name")
    region: Region = col("Region")
    stock_number: int = col("Stock Number")
    lane: Text = col("Lane")
    run: Text = col("Run")
    aisle: Text = col("Aisle")
    stall: Text = col("Stall")
    current_bid: Money = col("Current Bid")
    acv: Money = col("ACV")
    seller: Text = col("Seller")
    seller_type: SellerType = col("Seller Type")
    title: Text = col("Title/Sale Document")
    public: bool = col("Public")
    timed: bool = col("Timed Auction")
    offsite: bool = col("Offsite")
    market: Text = col("Market", "Country")

    @field_validator("auction_date", "inventory_time", mode="before")
    @classmethod
    def parse_date(cls, value: Any, info: ValidationInfo) -> Any:
        """'Wed Sep 03, 3:30pm CEDT / CEST' + rok z kontekstu -> datetime (strefa czasowa pomijana)."""
        if not isinstance(value, str):
            return value
        day, time = value.split(", ")
        time = re.sub(r"^(\d+)([ap]m)$", r"\1:00\2", time.split()[0])  # '9am' -> '9:00am'
        return datetime.strptime(f"{(info.context or {})['year']} {day} {time}", DATE_FORMAT)


@pydantic_dataclass(frozen=True, config=CONFIG)
class Vehicle(CsvModel):
    vin: Text = col("Vin#")
    year: int = col("Year")
    make: str = col("Make")
    model: Text = col("Model")
    series: Text = col("Series Name")
    vehicle_type: Text = col("Vehicle Type")
    vehicle_subtype: Text = col("Vehicle Subtype")
    body_style: Text = col("Body Style")
    odometer: Miles = col("Odometer")
    odo_status: Text = col("ODO Status")
    engine: Text = col("Engine")
    cylinders: Cylinders = col("Cylinders")
    fuel_type: FuelType | None = col("Fuel Type")
    transmission: Transmission | None = col("Transmission Type")
    drive_line: DriveLine | None = col("Drive Line Type")
    exterior_color: Text = col("Exterior Color")
    interior_color: Text = col("Interior Color")
    country_of_origin: Text = col("Country of Origin")
    primary_damage: Text = col("Primary Damage")
    secondary_damage: Text = col("Secondary Damage")
    loss_type: LossType | None = col("Loss Type")
    start_code: StartCode | None = col("Start Code")
    air_bags: Text = col("Air Bags")
    key: Text = col("Key")


@dataclass(frozen=True, slots=True)
class Record:
    auction: Auction
    vehicle: Vehicle


type Row = dict[str, str]

class RowSource(Protocol):
    def read(self, path: Path) -> list[Row]: ...

class CsvRowSource:
    def read(self, path: Path) -> list[Row]:
        with path.open(encoding="utf-8-sig", newline="") as file:
            return [*csv.DictReader(file)]


def year_from_filename(path: Path) -> int:
    """'Sales_List_09032025 (17).csv' -> 2025 (MMDDYYYY)."""
    if not (match := re.search(r"_(\d{8})", path.name)):
        raise ValueError(f"Brak daty w nazwie pliku: {path.name}")
    return datetime.strptime(match[1], "%m%d%Y").year


class RecordParser:
    _auction, _vehicle = TypeAdapter(Auction), TypeAdapter(Vehicle)

    def parse(self, rows: Iterable[Row], year: int) -> list[Record]:
        return [Record(self._auction.validate_python(row, context={"year": year}), self._vehicle.validate_python(row))
                for row in rows]


@dataclass
class RecordRepository:
    _records: list[Record] = field(default_factory=list)

    def add(self, *records: Record) -> None:
        self._records.extend(records)

    def __iter__(self) -> Iterator[Record]:
        return iter(self._records)

    def __len__(self) -> int:
        return len(self._records)


@dataclass
class AuctionLoader:
    source: RowSource
    parser: RecordParser
    repository: RecordRepository

    def _load_file(self, path: Path) -> list[Record]:
        print(f"{path.name} - START ({threading.current_thread().name})")
        records = self.parser.parse(self.source.read(path), year_from_filename(path))
        print(f"{path.name} - END ({threading.current_thread().name}, rekordów: {len(records)})")
        return records

    async def load(self, paths: Iterable[Path]) -> RecordRepository:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(asyncio.to_thread(self._load_file, path)) for path in paths]
        for task in tasks:
            self.repository.add(*task.result())
        return self.repository


async def main() -> None:
    loader = AuctionLoader(CsvRowSource(), RecordParser(), RecordRepository())
    repository = await loader.load(sorted((Path(__file__).parent / "data").glob("*.csv")))
    
    print(f"\n\nWczytano rekordów: {len(repository)}\n\n")
    print("Pierwsze 10 przykładowych rekordów:\n")
    for number, record in enumerate(repository, start=1):
        print(f"{number}. {record}\n")
        if number > 9:
            break


if __name__ == "__main__":
    asyncio.run(main())
