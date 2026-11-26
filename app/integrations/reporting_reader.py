import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.core.exceptions import AppError, DataUnavailable


class Product(BaseModel):
    part_number: str
    description: str
    category: str
    unit: str
    list_price: Decimal = Field(gt=0)
    status: str
    replaced_by: str
    primary_warehouse: str


class Customer(BaseModel):
    customer_id: str
    name: str
    region: str
    pricing_tier: str


class Contract(BaseModel):
    customer_id: str
    part_number: str
    contract_price: Decimal = Field(gt=0)
    valid_from: date
    valid_to: date


class Approver(BaseModel):
    model_config = ConfigDict(frozen=True)
    approver_id: str
    name: str
    role: str
    region: str
    backup_approver_id: str
    out_of_office_from: date | None
    out_of_office_to: date | None

    def is_out(self, today: date) -> bool:
        return bool(
            self.out_of_office_from
            and self.out_of_office_to
            and self.out_of_office_from <= today <= self.out_of_office_to
        )


class ExportMetadata(BaseModel):
    exported_at: AwareDatetime


class ReportingReader:
    """Read a fresh, validated snapshot. Never opens a reporting file for writing."""

    def __init__(self, directory: Path):
        try:
            self.products = {
                row.part_number: row for row in self._read(directory, "products", Product)
            }
            self.customers = {
                row.customer_id: row for row in self._read(directory, "customers", Customer)
            }
            self.contracts = self._read(directory, "contract_prices", Contract)
            self.approvers = {
                row.approver_id: row for row in self._read(directory, "approvers", Approver)
            }
            self.exported_at = ExportMetadata.model_validate_json(
                (directory / "export_metadata.json").read_text()
            ).exported_at
        except (OSError, ValueError, KeyError, csv.Error) as exc:
            raise DataUnavailable(
                "Reporting snapshot is unavailable or invalid; prices cannot be guessed"
            ) from exc

    @staticmethod
    def _read(directory: Path, name: str, model):
        with (directory / f"{name}.csv").open(newline="", encoding="utf-8") as source:
            return [
                model.model_validate(
                    {
                        key: (None if key.startswith("out_of_office_") and not value else value)
                        for key, value in row.items()
                    }
                )
                for row in csv.DictReader(source)
            ]

    def customer(self, customer_id: str) -> Customer:
        if customer_id not in self.customers:
            raise AppError(f"Unknown customer: {customer_id}")
        return self.customers[customer_id]

    def product(self, part_number: str) -> Product:
        if part_number not in self.products:
            raise AppError(f"Unknown product: {part_number}; pricing requires manual resolution")
        return self.products[part_number]

    def actor(self, actor_id: str) -> Approver:
        actor = self.approvers.get(actor_id)
        if not actor:
            raise AppError("Unknown user identity", 401)
        return actor
