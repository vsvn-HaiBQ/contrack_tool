from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STAGES = ("Dev", "Checklist", "Run test", "Fixbug", "Study & Est", "Test")
FIELDS = {"jp", "vn", "title", "group", "assignee", "status", "stage", "task_id", "percent", "est", "spent", "remain", "expected_date", "actual_date", "push_date", "expected_push_date", "updated_at", "notes", "notes_jp"}
METRICS = {"percent", "est", "spent", "remain", "expected_date", "actual_date", "push_date", "expected_push_date", "updated_at", "assignee", "notes", "notes_jp"}


class SheetMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: str = Field(min_length=1, max_length=100)
    header_row: int = Field(default=1, ge=1, le=500)
    columns: dict[str, str]
    stages: dict[str, dict[str, str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_mapping(self):
        from openpyxl.utils.cell import column_index_from_string
        if not (self.columns.get("jp") or self.columns.get("vn")):
            raise ValueError("Map at least one JP/VN identifier column")
        if set(self.columns) - FIELDS:
            raise ValueError("Unknown field in column mapping")
        for stage, metrics in self.stages.items():
            if stage not in STAGES or set(metrics) - METRICS:
                raise ValueError("Unknown stage or stage field")
        for col in [*self.columns.values(), *(v for m in self.stages.values() for v in m.values())]:
            if not col.isalpha() or not 1 <= column_index_from_string(col.upper()) <= 16384:
                raise ValueError("Columns must use Excel letters, e.g. A or AA")
        return self


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    box_file_id: str = Field(default="", pattern=r"^\d*$", max_length=100)
    layout: Literal["auto", "mapped", "estimate"] = "auto"
    include_defects: bool = True
    include_test: bool = True
    sheets: list[SheetMapping] = Field(min_length=1, max_length=30)
    percent_scale: Literal["points", "fraction"] = "points"
    remain_is_effort: bool = True
    required_stages: list[Literal["Dev", "Checklist", "Run test", "Fixbug", "Study & Est", "Test"]] = Field(default_factory=lambda: ["Dev", "Checklist", "Run test", "Fixbug"])
    stage_names: dict[str, Literal["Dev", "Checklist", "Run test", "Fixbug", "Study & Est", "Test"]] = Field(default_factory=dict)


def default_config():
    return SourceConfig(sheets=[SheetMapping(sheet="Estimate", columns={
        "jp": "A", "vn": "B", "title": "C", "assignee": "D", "status": "E",
        "est": "J", "spent": "K", "remain": "L", "expected_date": "M",
        "actual_date": "N", "push_date": "O", "notes": "P", "updated_at": "Q",
    }, stages={stage: {"percent": col} for stage, col in zip(STAGES[:4], "FGHI")})]).model_dump()


class Revision(BaseModel):
    revision: int = Field(ge=0)


class AnalyzeRequest(Revision):
    executor: Literal["server", "local"] = "server"


class LocalAnalysisCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["succeeded", "failed"]
    result: dict | None = None
    error: Literal["unavailable", "authentication", "timeout", "invalid_result", "model_unavailable", "reasoning_unsupported", "input_too_large", "cli_failed"] = "cli_failed"


class Editorial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pinned: bool = False
    position: int = Field(default=0, ge=0, le=100000)
    approved: bool = False
    summary_vi: str = Field(default="", max_length=10000)
    summary_jp: str = Field(default="", max_length=10000)
    impact_vi: str = Field(default="", max_length=10000)
    impact_jp: str = Field(default="", max_length=10000)
    next_vi: str = Field(default="", max_length=10000)
    next_jp: str = Field(default="", max_length=10000)
    question_vi: str = Field(default="", max_length=10000)
    question_jp: str = Field(default="", max_length=10000)
    internal_note: str = Field(default="", max_length=10000)


class EditDraft(Revision):
    editorials: dict[str, Editorial]
    acknowledgements: dict[str, str] = Field(default_factory=dict)
    is_weekly: bool | None = None


class FollowUpIn(BaseModel):
    ticket_key: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=10000)
    responsible: str = Field(min_length=1, max_length=200)
    due_date: date | None = None
    status: Literal["open", "resolved", "cancelled"] = "open"
    outcome: str = Field(default="", max_length=10000)

    @model_validator(mode="after")
    def check_outcome(self):
        if not self.question.strip() or not self.responsible.strip():
            raise ValueError("Question and responsible party cannot be blank")
        if self.status != "open" and not self.outcome.strip():
            raise ValueError("Record an outcome before closing a follow-up")
        return self
