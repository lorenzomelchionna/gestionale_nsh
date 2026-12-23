"""
WhatsApp inbox for the salon.

Guarded with `get_current_user`, not `require_admin`: answering clients is
day-to-day work that collaborators do too, and it exposes no financial data.
"""
from typing import Annotated, List, Optional

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import get_current_user, require_admin
from app.models.chat import ChatMessage, Conversation, MessageDirection
from app.models.registro_messaggi import RegistroMessaggio
from app.models.user import User
from app.schemas.chat import (
    ChatMessageOut, CollegaScheda, ConversationDetail, ConversationOut, NonLettiOut,
    ReplyRequest, SchedaStessoNumero, StatoCanaleOut,
)
from app.config import settings
from app.services.chat import (
    REPLY_WINDOW_HOURS, AllegatoNonDisponibile, can_reply_freely, collega_a_mano,
    etichetta_allegato, mark_read, scarica_allegato, schede_del_numero, send_reply,
    whatsapp_mode, window_expires_at,
)

router = APIRouter(prefix="/chat", tags=["Chat"])

log = logging.getLogger("nsh.whatsapp")

# Tipi che il browser mostra senza eseguire niente. Tutto il resto — un .html,
# un .svg, un file con un tipo inventato — si scarica e basta: servito «inline»
# dal dominio dell'API, un file mandato da chiunque su WhatsApp diventerebbe
# una pagina di quel dominio.
TIPI_DA_MOSTRARE = ("image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf")
FAMIGLIE_DA_MOSTRARE = ("audio/", "video/")


# Quanti messaggi manda una conversazione aperta, che la pagina rilegge ogni
# pochi secondi. I più vecchi si chiedono con `prima_di`.
MESSAGGI_PER_VOLTA = 100


def _decorate(conv: Conversation, ultimo: Optional[ChatMessage] = None) -> ConversationOut:
    """Fill the display-only fields the UI needs but the table does not store."""
    out = ConversationOut.model_validate(conv)

    if conv.client:
        out.display_name = f"{conv.client.first_name} {conv.client.last_name}".strip()
    else:
        out.display_name = conv.contact_name or conv.phone

    out.can_reply_freely = can_reply_freely(conv)
    out.window_expires_at = window_expires_at(conv)

    if ultimo is not None:
        prefix = "" if ultimo.direction == MessageDirection.inbound else "Tu: "
        testo = ultimo.body or (
            etichetta_allegato(ultimo.media[0]["content_type"]) if ultimo.media else ""
        )
        out.last_message_preview = f"{prefix}{testo[:80]}"

    return out


async def _load(db: AsyncSession, conversation_id: int) -> Conversation:
    conv = (await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.client))
        .where(Conversation.id == conversation_id)
    )).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversazione non trovata")
    return conv


@router.get("/conversations", response_model=List[ConversationOut])
async def list_conversations(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    archived: bool = Query(False),
):
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.client))
        .where(Conversation.is_archived == archived)
        .order_by(Conversation.last_message_at.desc().nullslast())
    )
    conversazioni = result.scalars().all()
    ultimi = await _ultimi_messaggi(db, [c.id for c in conversazioni])
    return [_decorate(c, ultimi.get(c.id)) for c in conversazioni]


async def _ultimi_messaggi(db: AsyncSession, ids: List[int]) -> dict[int, ChatMessage]:
    """L'ultimo messaggio di ogni conversazione, e solo quello."""
    righe = await db.execute(
        select(ChatMessage)
        .ext(distinct_on(ChatMessage.conversation_id))
        .where(ChatMessage.conversation_id.in_(ids))
        .order_by(ChatMessage.conversation_id, ChatMessage.id.desc())
    )
    return {m.conversation_id: m for m in righe.scalars()}


@router.get("/unread-count", response_model=NonLettiOut)
async def unread_count(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Il numero sul menu, e l'ultimo messaggio arrivato.

    Chiamato ogni pochi secondi da ogni scheda aperta del gestionale, quindi
    resta leggero: una somma e una riga sola.

    `ultimo` c'è per gli avvisi (suono, notifica), e non si possono basare sul
    solo conteggio: una conversazione lasciata aperta sullo schermo si segna
    letta a ogni aggiornamento, e il conteggio non salirebbe mai proprio per
    i messaggi di chi si sta seguendo. L'id del messaggio invece cresce
    sempre: la pagina avvisa quando ne vede uno più alto dell'ultimo visto.
    """
    total = (await db.execute(
        select(Conversation.unread_count).where(Conversation.is_archived == False)  # noqa: E712
    )).scalars().all()

    ultimo = (await db.execute(
        select(ChatMessage)
        .options(selectinload(ChatMessage.conversation).selectinload(Conversation.client))
        .where(ChatMessage.direction == MessageDirection.inbound)
        .order_by(ChatMessage.id.desc())
        .limit(1)
    )).scalar_one_or_none()

    return {"unread": sum(total), "ultimo": _ultimo_in_arrivo(ultimo)}


def _ultimo_in_arrivo(msg: Optional[ChatMessage]) -> Optional[dict]:
    if msg is None:
        return None
    conv = msg.conversation
    nome = (
        f"{conv.client.first_name} {conv.client.last_name}".strip()
        if conv.client else (conv.contact_name or conv.phone)
    )
    testo = msg.body or (etichetta_allegato(msg.media[0]["content_type"]) if msg.media else "")
    return {
        "id": msg.id,
        "conversation_id": conv.id,
        "display_name": nome,
        "preview": testo[:120],
        "created_at": msg.created_at.isoformat() if msg.created_at else None,
    }


@router.get("/status", response_model=StatoCanaleOut)
async def channel_status(
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    Whether the WhatsApp channel is live.

    Until the salon's number is migrated the deployment runs on Twilio's shared
    sandbox, which only reaches people who sent the join code. The UI surfaces
    this so nobody assumes a reply reached a client when it did not.
    """
    mode = whatsapp_mode()
    return {
        "mode": mode,
        "is_live": mode == "production",
        "from_number": settings.TWILIO_WHATSAPP_FROM or None,
        "reply_window_hours": REPLY_WINDOW_HOURS,
    }


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    prima_di: Optional[int] = Query(None, description="Solo i messaggi con id minore: i più vecchi"),
):
    conv = await _load(db, conversation_id)
    # Opening the thread is what marks it read.
    await mark_read(db, conv)
    return await _dettaglio(db, conv, prima_di)


async def _dettaglio(
    db: AsyncSession, conv: Conversation, prima_di: Optional[int] = None,
) -> ConversationDetail:
    q = select(ChatMessage).where(ChatMessage.conversation_id == conv.id)
    if prima_di is not None:
        q = q.where(ChatMessage.id < prima_di)
    righe = (await db.execute(
        q.order_by(ChatMessage.id.desc()).limit(MESSAGGI_PER_VOLTA + 1)
    )).scalars().all()
    out = ConversationDetail(**_decorate(conv).model_dump())
    out.altri_messaggi = len(righe) > MESSAGGI_PER_VOLTA
    out.messages = [
        ChatMessageOut.model_validate(m) for m in reversed(righe[:MESSAGGI_PER_VOLTA])
    ]
    out.schede_stesso_numero = [
        SchedaStessoNumero(id=c.id, nome=f"{c.first_name} {c.last_name}".strip())
        for c in await schede_del_numero(db, conv.phone)
    ]
    return out


@router.put("/conversations/{conversation_id}/client", response_model=ConversationDetail)
async def link_client(
    conversation_id: int,
    payload: CollegaScheda,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Collega la chat a una delle schede col suo numero.

    Staff come il resto della chat: chi risponde è chi sa chi sta scrivendo.
    Si sceglie solo fra le schede che hanno già quel numero, quindi non
    rivela né sposta niente che la scheda non dica già.
    """
    conv = await _load(db, conversation_id)
    try:
        await collega_a_mano(db, conv, payload.client_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await db.refresh(conv, ["client"])
    return await _dettaglio(db, conv)


@router.post("/conversations/{conversation_id}/reply", response_model=ChatMessageOut)
async def reply(
    conversation_id: int,
    payload: ReplyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    conv = await _load(db, conversation_id)

    if not can_reply_freely(conv):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Finestra di risposta scaduta: WhatsApp consente messaggi liberi "
                "solo entro 24 ore dall'ultimo messaggio del cliente. Oltre, "
                "servono i template approvati."
            ),
        )

    message = await send_reply(db, conv, payload.body, sent_by_user_id=current_user.id)
    return ChatMessageOut.model_validate(message)


@router.patch("/conversations/{conversation_id}/archive", response_model=ConversationOut)
async def set_archived(
    conversation_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    archived: bool = Query(True),
):
    conv = await _load(db, conversation_id)
    conv.is_archived = archived
    await db.flush()
    return _decorate(conv, (await _ultimi_messaggi(db, [conv.id])).get(conv.id))


@router.get("/messages/{message_id}/media/{index}")
async def message_media(
    message_id: int,
    index: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Un allegato di un messaggio, preso da Twilio con le credenziali del salone.

    Passa da qui perché l'URL di Twilio senza credenziali risponde 401: la
    pagina non potrebbe mostrarlo, e dargli le credenziali vorrebbe dire
    consegnare l'account Twilio a ogni browser dello staff.
    """
    msg = await db.get(ChatMessage, message_id)
    allegati = (msg.media or []) if msg else []
    if not 0 <= index < len(allegati):
        raise HTTPException(status_code=404, detail="Allegato non trovato")

    try:
        contenuto, tipo = await scarica_allegato(allegati[index]["url"])
    except AllegatoNonDisponibile:
        log.exception("allegato WhatsApp non scaricato", extra={"id_messaggio": message_id})
        raise HTTPException(status_code=502, detail="Allegato non disponibile al momento")

    tipo = (tipo or allegati[index].get("content_type") or "").split(";")[0].strip().lower()
    da_mostrare = tipo in TIPI_DA_MOSTRARE or tipo.startswith(FAMIGLIE_DA_MOSTRARE)
    return Response(
        content=contenuto,
        media_type=tipo if da_mostrare else "application/octet-stream",
        headers={
            "Content-Disposition": "inline" if da_mostrare else "attachment",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            # Privata: è la foto di una cliente, nessuna cache condivisa deve tenerla.
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(require_admin)],
):
    """Cancella una conversazione e tutti i suoi messaggi, per sempre.

    Solo admin, a differenza del resto della chat: archiviare si annulla,
    questo no. Cancella la copia del gestionale e basta — Twilio tiene il suo
    registro, e se la persona riscrive nasce una conversazione nuova.
    """
    conv = await _load(db, conversation_id)
    messaggi = await db.execute(
        delete(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
    )
    # Le risposte scritte in chat stanno anche nel registro dei messaggi, col
    # testo: «cancella la chat» vuol dire anche quelle.
    await db.execute(delete(RegistroMessaggio).where(
        RegistroMessaggio.tipo == "risposta_chat", RegistroMessaggio.destinatario == conv.phone,
    ))
    await db.execute(delete(Conversation).where(Conversation.id == conversation_id))
    log.info(
        "conversazione WhatsApp cancellata",
        extra={"id_conversazione": conversation_id, "messaggi": messaggi.rowcount},
    )
