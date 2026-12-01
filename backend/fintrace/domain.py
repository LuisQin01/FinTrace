"""Strict package contracts. Review provenance is supplied, never invented."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PREDICATES = ('DIRECT_EQUITY', 'DISCLOSED_CONTROL', 'BRAND_OWNER')


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(min_length=1, max_length=200)
    snapshot_id: str = Field(min_length=1, max_length=200)


class Entity(Record):
    canonical_name: str = Field(min_length=1, max_length=300)
    entity_type: Literal['company', 'brand']
    aliases_json: str

    @field_validator('aliases_json')
    @classmethod
    def aliases(cls, value):
        aliases = json.loads(value)
        if not isinstance(aliases, list) or any(not isinstance(v, str) or not v.strip() for v in aliases):
            raise ValueError('aliases_json must be an array of nonempty strings')
        return value


class Report(Record):
    title: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    source_url: str = Field(pattern=r'^https?://[^\s]+$')
    reporting_period: str = Field(min_length=1)
    retrieved_at: str
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    source_rights_note: str = Field(min_length=1)
    local_path: str | None = None
    normalized_text_path: str | None = None
    redistribution_allowed: bool = False

    @field_validator('retrieved_at')
    @classmethod
    def timestamp(cls, value):
        if datetime.fromisoformat(value).tzinfo is None:
            raise ValueError('timestamp requires timezone')
        return value


class Evidence(Record):
    report_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    pdf_page_index: int = Field(ge=1)
    locator_json: str
    quote_match_status: Literal['matched', 'unmatched', 'not_checked']
    print_page_label: str | None = None

    @model_validator(mode='after')
    def locator(self):
        obj = json.loads(self.locator_json)
        if not isinstance(obj, dict) or obj.get('pdf_page_index') != self.pdf_page_index:
            raise ValueError('locator page mismatch')
        start, end = obj.get('text_start'), obj.get('text_end')
        if type(start) is not int or type(end) is not int or start < 0 or end <= start:
            raise ValueError('locator requires text_start and text_end')
        return self


class Assertion(Record):
    subject_id: str = Field(min_length=1)
    predicate: Literal['DIRECT_EQUITY', 'DISCLOSED_CONTROL', 'BRAND_OWNER']
    object_id: str = Field(min_length=1)
    review_status: Literal['candidate', 'human_reviewed', 'rejected', 'fixture_verified']
    observed_in_report_id: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    equity_pct_decimal: str | None = None
    qualifier_text: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    conflict_group_id: str | None = None
    reviewer: str | None = None
    reviewed_at: str | None = None

    @model_validator(mode='after')
    def semantics(self):
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError('duplicate evidence IDs')
        if self.equity_pct_decimal is not None:
            try:
                amount = Decimal(self.equity_pct_decimal)
                if not amount.is_finite() or not Decimal(0) <= amount <= Decimal(100):
                    raise ValueError('equity percentage outside 0..100')
            except InvalidOperation as exc:
                raise ValueError('invalid decimal percentage') from exc
            if self.predicate != 'DIRECT_EQUITY':
                raise ValueError('equity percentage only valid for DIRECT_EQUITY')
        for value in (self.valid_from, self.valid_to):
            if value is not None:
                date.fromisoformat(value)
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError('reversed validity interval')
        if self.review_status == 'human_reviewed':
            if not self.reviewer or not self.reviewer.strip() or not self.reviewed_at:
                raise ValueError('human review requires real reviewer and timestamp supplied by data owner')
            if datetime.fromisoformat(self.reviewed_at).tzinfo is None:
                raise ValueError('review timestamp requires timezone')
        return self


class Manifest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    schema_version: Literal['1']
    normalization_version: Literal['1']
    snapshot_id: str = Field(min_length=1, max_length=200)
    dataset_kind: Literal['fixture', 'live']
    title: str = Field(min_length=1)
    version: str = Field(min_length=1)
    reporting_period: str = Field(min_length=1)
    files: dict[str, str]
