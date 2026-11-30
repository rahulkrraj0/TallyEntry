import uuid
from datetime import date, datetime

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


GST_STATES = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
}
GST_REGISTRATION_TYPES = ("Regular", "Composition", "Unregistered", "SEZ", "Deemed Export")


class DiscoveredCompany(BaseModel):
    """Normalized shape the adapter must produce from the connector's response."""

    tally_guid: str
    name: str
    tally_version: str | None = None
    financial_year_start: date | None = None
    financial_year_end: date | None = None


class CompanyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    connector_id: uuid.UUID
    tally_guid: str
    name: str
    display_name: str | None = None
    gstin: str | None = None
    gst_state: str | None = None
    gst_registration_type: str | None = None
    tally_version: str | None = None
    financial_year_start: date | None = None
    financial_year_end: date | None = None
    last_discovered_at: datetime


class CompanyUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=255)
    gstin: str | None = Field(default=None, max_length=15)
    gst_state: str | None = Field(default=None, max_length=100)
    gst_registration_type: Literal["Regular", "Composition", "Unregistered", "SEZ", "Deemed Export"] | None = None

    @field_validator("gstin")
    @classmethod
    def _normalize_gstin(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip().upper()
        if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", normalized):
            raise ValueError("Enter a valid 15-character GSTIN")
        return normalized

    @field_validator("gst_state")
    @classmethod
    def _normalize_gst_state(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        state = value.strip()
        if state not in GST_STATES.values():
            raise ValueError("Choose a valid Indian GST state")
        return state

    @model_validator(mode="after")
    def _validate_gst_registration(self):
        if self.gstin and self.gst_state:
            state_code = self.gstin[:2]
            if GST_STATES.get(state_code) != self.gst_state:
                raise ValueError("GSTIN state code does not match the selected company state")
        if self.gstin and "gst_state" in self.model_fields_set and not self.gst_state:
            raise ValueError("Company state is required when a GSTIN is set")
        return self


class CompanyConnectorUpdate(BaseModel):
    connector_id: uuid.UUID
