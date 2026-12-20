"""Il server non deve togliere niente alle app già installate.

Se il primo test fallisce: `python scripts/contratto_app.py`, e il file
aggiornato va nello stesso commit. Se lo script si rifiuta, la modifica
romperebbe i telefoni: va fatta aggiungendo invece di togliere.
"""
import copy
import json

import pytest

from scripts.contratto_app import FILE, attuale, in_testo, rotture

BASE = {
    "paths": {"/x": {"post": {
        "x-permesso": "staff",
        "parameters": [{"in": "query", "name": "q", "required": False,
                        "schema": {"type": "string", "maxLength": 10}}],
        "requestBody": {"required": True, "content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/In"}}}},
        "responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Out"}}}}},
    }}},
    "components": {"schemas": {
        "In": {"type": "object", "required": ["a"], "properties": {
            "a": {"type": "string"}, "b": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
            "lista": {"type": "array"}}},
        "Out": {"type": "object", "required": ["id", "stato"], "properties": {
            "id": {"type": "integer"},
            "stato": {"type": "string", "enum": ["x", "y"]},
            "mappa": {"type": "object", "additionalProperties": {"type": "integer"}},
            "nota": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "figli": {"type": "array", "items": {"$ref": "#/components/schemas/Out"}}}},
    }},
}


def con(modifica) -> list[str]:
    nuovo = copy.deepcopy(BASE)
    modifica(nuovo, nuovo["paths"]["/x"]["post"],
             nuovo["components"]["schemas"]["In"], nuovo["components"]["schemas"]["Out"])
    return rotture(BASE, nuovo)


def test_il_file_e_aggiornato():
    nuovo, scritto = attuale(), json.loads(FILE.read_text())
    assert rotture({**scritto, "x-rotture": []}, nuovo) == []
    nuovo["x-rotture"] = scritto["x-rotture"]
    assert FILE.read_text() == in_testo(nuovo), "lancia: python scripts/contratto_app.py"


def test_uguale_a_se_stesso():
    assert con(lambda *_: None) == []


COMPATIBILI = {
    "campo in più nella risposta": lambda d, op, i, o: o["properties"].update(n={"type": "string"}),
    "campo facoltativo nella richiesta": lambda d, op, i, o: i["properties"].update(n={"type": "string"}),
    "campo della richiesta ora facoltativo": lambda d, op, i, o: i.pop("required"),
    "nota sempre presente": lambda d, op, i, o: o["properties"].update(nota={"type": "string"}),
    "parametro facoltativo nuovo": lambda d, op, i, o: op["parameters"].append(
        {"in": "query", "name": "z", "schema": {"type": "string"}}),
    "permesso più largo": lambda d, op, i, o: op.update({"x-permesso": "public"}),
    "mappa chiusa nella risposta": lambda d, op, i, o: o.update(additionalProperties=False),
    "limite più largo": lambda d, op, i, o: op["parameters"][0]["schema"].update(maxLength=20),
}
INCOMPATIBILI = {
    "rotta tolta": lambda d, op, i, o: d["paths"].clear(),
    "campo tolto": lambda d, op, i, o: o["properties"].pop("id"),
    "campo annidato tolto": lambda d, op, i, o: o["properties"].update(
        figli={"type": "array", "items": {"type": "object", "properties": {}}}),
    "tipo cambiato": lambda d, op, i, o: o["properties"].update(id={"type": "string"}),
    "campo che può mancare": lambda d, op, i, o: o["required"].remove("id"),
    "campo che può essere null": lambda d, op, i, o: o["properties"].update(
        id={"anyOf": [{"type": "integer"}, {"type": "null"}]}),
    "valore nuovo": lambda d, op, i, o: o["properties"]["stato"]["enum"].append("z"),
    "richiesta: campo obbligatorio": lambda d, op, i, o: i["required"].append("b"),
    "richiesta: null non accettato": lambda d, op, i, o: i["properties"].update(b={"type": "integer"}),
    "richiesta: campo tolto": lambda d, op, i, o: i["properties"].pop("b"),
    "parametro tolto": lambda d, op, i, o: op["parameters"].clear(),
    "parametro obbligatorio": lambda d, op, i, o: op["parameters"][0].update(required=True),
    "limite più stretto": lambda d, op, i, o: op["parameters"][0]["schema"].update(maxLength=5),
    "valore predefinito di un parametro": lambda d, op, i, o: op["parameters"][0]["schema"].update(default="z"),
    "da staff ad admin": lambda d, op, i, o: op.update({"x-permesso": "admin"}),
    "richiesta: campi liberi rifiutati": lambda d, op, i, o: i.update(additionalProperties=False),
    "mappa con valori diversi": lambda d, op, i, o: o["properties"].update(
        mappa={"type": "object", "additionalProperties": {"type": "string"}}),
    "parola che il confronto non conosce": lambda d, op, i, o: i["properties"]["a"].update(multipleOf=5),
    "elementi ora di un tipo": lambda d, op, i, o: i["properties"].update(
        lista={"type": "array", "items": {"type": "string"}}),
    "stato di risposta cambiato": lambda d, op, i, o: op["responses"].update(
        {"201": op["responses"].pop("200")}),
}


@pytest.mark.parametrize("nome", COMPATIBILI)
def test_aggiungere_si_puo(nome):
    assert con(COMPATIBILI[nome]) == []


@pytest.mark.parametrize("nome", INCOMPATIBILI)
def test_togliere_no(nome):
    assert con(INCOMPATIBILI[nome]) != []
