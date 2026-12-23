from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.chat import MessageDirection, MessageStatus


class ChatMediaOut(BaseModel):
    """Un allegato come lo vede la pagina: il tipo e la posizione, per
    chiederlo a `/chat/messages/{id}/media/{index}`. L'URL di Twilio no: con
    le credenziali dell'account apre il file, ed è il backend a usarlo."""
    index: int
    content_type: str


class ChatMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    direction: MessageDirection
    body: str
    status: MessageStatus
    error: Optional[str] = None
    sent_by_user_id: Optional[int] = None
    created_at: datetime
    media: List[ChatMediaOut] = []

    @field_validator("media", mode="before")
    @classmethod
    def solo_il_tipo(cls, value):
        return [
            {"index": i, "content_type": m.get("content_type") or "application/octet-stream"}
            for i, m in enumerate(value or [])
        ]


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    phone: str
    client_id: Optional[int] = None
    contact_name: Optional[str] = None
    last_message_at: Optional[datetime] = None
    last_inbound_at: Optional[datetime] = None
    unread_count: int
    is_archived: bool

    # Resolved for display; the client record wins over the WhatsApp profile name.
    display_name: str = ""
    last_message_preview: Optional[str] = None
    # Meta's customer service window: free text is only allowed while open.
    can_reply_freely: bool = False
    window_expires_at: Optional[datetime] = None


class SchedaStessoNumero(BaseModel):
    id: int
    nome: str


class ConversationDetail(ConversationOut):
    # Gli ultimi; se `altri_messaggi`, i più vecchi si chiedono con `prima_di`.
    messages: List[ChatMessageOut] = []
    altri_messaggi: bool = False
    # Le schede in uso col numero della chat. Più di una: il nome non si
    # sceglie da solo, lo sceglie il salone (e se sono la stessa persona, le
    # unisce).
    schede_stesso_numero: List[SchedaStessoNumero] = []


class CollegaScheda(BaseModel):
    client_id: int


# Oltre, Twilio rifiuta il messaggio.
MAX_RISPOSTA = 1600


class ReplyRequest(BaseModel):
    # Il contratto dell'app aveva 4000: il tetto vero sta nel validatore.
    body: str = Field(min_length=1, max_length=4000)

    @field_validator("body")
    @classmethod
    def _entro_twilio(cls, v: str) -> str:
        if len(v) > MAX_RISPOSTA:
            raise ValueError(f"Al massimo {MAX_RISPOSTA} caratteri")
        return v


class UltimoInArrivo(BaseModel):
    id: int
    conversation_id: int
    display_name: str
    preview: str
    created_at: Optional[str] = None


class NonLettiOut(BaseModel):
    """`GET /chat/unread-count`."""
    unread: int
    ultimo: Optional[UltimoInArrivo] = None


class StatoCanaleOut(BaseModel):
    """`GET /chat/status`."""
    mode: str
    is_live: bool
    from_number: Optional[str] = None
    reply_window_hours: int
