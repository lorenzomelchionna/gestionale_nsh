from datetime import datetime, date, time
from typing import Optional
from pydantic import BaseModel, model_validator


class ExtraDayCreate(BaseModel):
    collaborator_id: int
    date: date
    start_time: time
    end_time: time
    notes: Optional[str] = None

    @model_validator(mode="after")
    def _ore_in_ordine(self):
        if self.end_time <= self.start_time:
            raise ValueError("L'ora di fine deve essere successiva a quella di inizio.")
        return self


class ExtraDayOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    collaborator_id: int
    date: date
    start_time: time
    end_time: time
    notes: Optional[str] = None
    created_at: datetime
