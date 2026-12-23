from datetime import date as Data, datetime
from math import isfinite
from typing import Optional
from pydantic import BaseModel, field_validator


class ExpenseCreate(BaseModel):
    description: str
    amount: float
    category: str
    date: Data
    notes: Optional[str] = None

    @field_validator("amount")
    @classmethod
    def _importo_sensato(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and (not isfinite(v) or not 0 < v <= 1_000_000):
            raise ValueError("L'importo deve essere maggiore di zero")
        return v


class ExpenseUpdate(ExpenseCreate):
    description: Optional[str] = None
    amount: Optional[float] = None
    category: Optional[str] = None
    # Il tipo ha un altro nome di proposito: con `date: Optional[date] = None`
    # Python legge il secondo `date` dopo il primo, cioè None.
    date: Optional[Data] = None


class ExpenseOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    description: str
    amount: float
    category: str
    date: Data
    notes: Optional[str] = None
    created_at: datetime
