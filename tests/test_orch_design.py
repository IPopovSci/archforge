"""Preflight for the paired design tickets at the compiler and planning boundaries."""
import json
from pathlib import Path

import harness

ROOT = Path(__file__).resolve().parents[1]


def read_ticket(ticket_id):
    path = ROOT / "tickets" / f"{ticket_id}.json"
    ticket = harness.Ticket.model_validate_json(path.read_bytes())
    assert ticket.id == ticket_id
    return ticket


def test_intents_fit_compiler_context_lookup(monkeypatch):
    """Exercise the compiler's input guard without rebuilding the Trail index."""
    queries = []

    def trail_ask(command, query, *args):
        assert command == "ask"
        queries.append(query)
        return json.dumps({"hits": []})

    monkeypatch.setattr(harness, "trail", trail_ask)
    catalog = harness.Catalog(version=1, revision="baseline", modules={})
    for ticket_id in ("ORCH-1", "DOC-INTAKE-1"):
        ticket = read_ticket(ticket_id)
        harness._context(ticket.intent, catalog)
        assert queries[-1] == ticket.intent


def test_design_ticket_handoff_resolves():
    orchestrator = read_ticket("ORCH-1")
    intake = read_ticket("DOC-INTAKE-1")
    plan = read_ticket("FEAT-DAG-001")
    for producer, consumer in ((intake, orchestrator), (orchestrator, intake)):
        assert consumer.id in producer.intent
        assert plan.id in producer.intent
    assert orchestrator.requirements.keys().isdisjoint(intake.requirements)
