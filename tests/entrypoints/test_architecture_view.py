"""The architecture map read by priority — the composition, then each context: domain, use
cases, events, integrations, access, surface, health — as JSON for an agent and Markdown for a
person, both from the same view.

The composition is the one `test_architecture` builds: Billing issues invoices and calls
Payments; Payments handles `InvoiceIssued` and calls Billing back.
"""

import json
import sys

import pytest

from sincpro_framework import BoundedContext, Feature
from sincpro_framework.ddd import Condition, Operator
from sincpro_framework.entrypoints import (
    architecture_markdown,
    architecture_of,
    architecture_review,
    architecture_view,
    architecture_views,
    export_architecture_view,
)
from sincpro_framework.entrypoints.__main__ import main
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions import Interaction
from sincpro_framework.introspection import entity_tags
from sincpro_framework.plugins.auth import AccessControl
from tests.entrypoints.test_architecture import (
    ApproveInvoice,
    Bill,
    CommandSettleLines,
    Invoice,
    Line,
    NoteState,
    OpenReview,
    Payment,
    QueryPaidAmount,
    QueryUnpaidInvoices,
    composed,
    with_ledger,
)

PRIORITY = [
    "level",
    "context",
    "version",
    "overview",
    "domain",
    "use_cases",
    "events",
    "integrations",
    "access",
    "surface",
    "health",
]


def test_a_context_is_read_by_priority_domain_first(monkeypatch):
    billing, payments = composed(monkeypatch)

    view = architecture_view(architecture_of([billing, payments]), "billing")

    assert list(view) == PRIORITY
    entities = {one["entity"]: one for one in view["domain"]["entities"]}
    invoice = entities["Invoice"]
    assert invoice["active_record"] is True
    assert invoice["fields"] == {"customer": "str", "total": "int"}
    assert invoice["emits"] == ["issued", "noted"]
    own, _, owed = invoice["row_access"]
    assert (own["rule"], own["granted_by"], own["only_inside"]) == (
        "own invoices",
        "billing.invoice.issue",
        [],
    )
    assert own["declared_at"].startswith("tests/entrypoints/test_architecture.py:")
    assert (owed["granted_by"], owed["only_inside"]) == (None, ["QueryUnpaidInvoices"])
    (total,) = invoice["field_access"]
    assert (total["field"], total["read"], total["change"]) == (
        "total",
        ["billing.invoice.supervise"],
        [],
    )
    assert invoice["use_cases"] == {"feature": 1}
    assert view["overview"]["calls"] == ["payments"]
    assert view["overview"]["called_by"] == ["payments"]


def test_use_cases_are_grouped_under_the_entity_they_serve_and_an_interaction_is_one(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)

    use_cases = architecture_view(architecture_of([billing, payments]), "billing")[
        "use_cases"
    ]

    issue = use_cases["Invoice"][0]
    assert issue["use_case"] == "CommandIssueInvoice"
    assert issue["writes"] == ["Invoice"]
    assert issue["calls"] == ["payments.QueryPaidAmount"]
    assert issue["emits"] == ["issued"]  # through `invoice.issue()`, the entity's own method
    assert list(use_cases)[-1] == "(no entity)"
    untagged = {one["use_case"]: one for one in use_cases["(no entity)"]}
    assert "QueryUnpaidInvoices" in untagged  # it reads, tagged with nothing
    invoice = {one["use_case"]: one for one in use_cases["Invoice"]}
    note = invoice["NoteOnInvoice"]  # untagged, but it writes invoices
    assert note["kind"] == "interaction"
    assert [one["operation"] for one in note["operations"]] == ["write"]
    assert note["writes_itself"] == ["write"]
    assert "read" in note["generated_operations"]
    assert "NoteOnInvoiceRead" not in invoice


def test_events_integrations_access_and_health_close_the_context(monkeypatch):
    billing, payments = composed(monkeypatch)

    view = architecture_view(architecture_of([billing, payments]), "billing")

    issued = next(one for one in view["events"] if one["event"] == "issued")
    assert issued["emitted_by"] == ["Invoice", "CommandIssueInvoice"]
    assert issued["handled_by"] == ["tests.architecture.invoice.v1.issued"]
    assert issued["published"] is True
    outgoing = {(one["to"], one["by"]): one for one in view["integrations"]["outgoing"]}
    assert outgoing[("payments", "bus")]["receives"] == ["payments.QueryPaidAmount"]
    assert ("payments", "active_record") in outgoing
    assert view["integrations"]["incoming"][0]["from"] == "payments"
    assert view["access"]["open_to_anyone"] == ["QueryUnpaidInvoices", "WriteNote"]
    assert view["access"]["requires_permission"] == {
        "CommandIssueInvoice": "billing.invoice.issue"
    }
    assert "  - `CommandIssueInvoice`: billing.invoice.issue" in architecture_markdown(view)
    assert [
        (one["entity"], one["rule"], one["only_inside"])
        for one in view["access"]["row_access_only_inside"]
    ] == [("Invoice", "what is owed, to list unpaid", ["QueryUnpaidInvoices"])]
    assert view["surface"] is None  # no gateway was mapped
    assert view["health"]["problems"]
    assert all("billing" in one for one in view["health"]["problems"])


def test_the_composition_has_a_row_per_context_and_every_edge(monkeypatch):
    billing, payments = composed(monkeypatch)

    view = architecture_view(architecture_of([billing, payments]))

    assert view["level"] == "composition"
    assert [one["context"] for one in view["contexts"]] == ["billing", "payments"]
    assert "Invoice" in view["contexts"][0]["entities"]
    assert {(one["from"], one["to"]) for one in view["integrations"]} >= {
        ("billing", "payments"),
        ("payments", "billing"),
    }
    assert view["events"]["total"] == 2
    assert "billing.QueryUnpaidInvoices" in view["use_cases"]["untagged_use_cases"]
    with pytest.raises(ProgrammingError, match="no bounded context 'shipping'"):
        architecture_view(architecture_of([billing, payments]), "shipping")


def test_the_markdown_tells_the_same_view_in_the_same_order(monkeypatch):
    billing, payments = composed(monkeypatch)
    architecture = architecture_of([billing, payments])

    page = architecture_markdown(architecture_view(architecture, "billing"))
    index = architecture_markdown(architecture_view(architecture))

    headings = [line for line in page.splitlines() if line.startswith("## ")]
    assert headings == [
        "## 1. Domain",
        "## 2. Use cases, by the entity they serve",
        "## 3. Events",
        "## 4. Integrations",
        "## 5. Who may do what",
        "## 7. Health",
    ]
    assert "### Invoice · Active Record — `tests/entrypoints/" in page
    assert "  - «own invoices» granted by billing.invoice.issue — `tests/" in page
    assert "**Terms**" in page and "- **Row access**:" in page
    assert "- `total`: int" in page
    assert "**NoteOnInvoice** — interaction" in page and "· writes itself: write" in page
    assert "| **billing** | Invoice" in index
    assert 'c0["billing"] -->|calls| c1["payments"]' in index


def test_the_views_and_their_files_are_the_same_bytes_every_time(monkeypatch, tmp_path):
    billing, payments = composed(monkeypatch)

    version = export_architecture_view([billing, payments], tmp_path / "one")
    again = export_architecture_view([billing, payments], tmp_path / "two")

    assert version == again == architecture_of([billing, payments])["version"]
    written = sorted(path.name for path in (tmp_path / "one").iterdir())
    assert written == [
        "billing.json",
        "billing.md",
        "index.json",
        "index.md",
        "payments.json",
        "payments.md",
    ]
    for name in written:
        assert (tmp_path / "one" / name).read_bytes() == (
            tmp_path / "two" / name
        ).read_bytes()
    assert json.loads((tmp_path / "one" / "billing.json").read_text()) == architecture_view(
        architecture_of([billing, payments]), "billing"
    )


def test_the_review_reads_the_view_and_the_whole_map_only_when_asked(monkeypatch):
    billing, payments = composed(monkeypatch)

    review = architecture_review([billing, payments])
    one = architecture_review([billing, payments], "payments")

    assert review.index("1. Domain:") < review.index("# Architecture")
    assert "# billing" in review and "# payments" in review
    assert "# payments" in one and "# billing" not in one
    assert "Architecture map:" not in review
    assert "Architecture map:" in architecture_review([billing, payments], full=True)


def test_the_command_line_prints_the_view_as_json_or_markdown_or_writes_it(
    monkeypatch, capsys, tmp_path
):
    billing, payments = composed(monkeypatch)
    module = sys.modules["tests.entrypoints.test_architecture"]
    monkeypatch.setattr(module, "COMPOSED", [billing, payments], raising=False)
    target = "tests.entrypoints.test_architecture:COMPOSED"
    architecture = architecture_of([billing, payments])

    assert main(["architecture", target, "--view", "--bounded-context", "billing"]) == 0
    assert json.loads(capsys.readouterr().out) == architecture_views(architecture, "billing")
    assert main(["architecture", target, "--view", "--format", "markdown"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("# Architecture") and "# payments" in printed
    assert main(["architecture", target, "--view", "--out", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == architecture["version"]
    assert (tmp_path / "index.md").exists()
    assert main(["architecture", target, "--bounded-context", "payments"]) == 0
    assert list(json.loads(capsys.readouterr().out)["contexts"]) == ["payments"]


def test_each_operation_says_who_may_call_it_what_it_reads_and_where_it_is(monkeypatch):
    """Each operation carries the gate the map read for its own Command, what it reads and
    where its method is — the interaction lends none of its start's to the others."""
    billing, payments = composed(monkeypatch)

    @billing.interaction
    class ReviewTotals(Interaction[NoteState]):
        @billing.interaction.operation
        def start(self, dto: OpenReview) -> None:
            self.state.text = str(Invoice.fetch_all())

        @billing.interaction.operation
        def approve(self, dto: ApproveInvoice) -> None:
            self.state.text = "approved"

    architecture = architecture_of([billing, payments])
    view = architecture_view(architecture, "billing")
    told = next(
        one
        for group in view["use_cases"].values()
        for one in group
        if one["use_case"] == "ReviewTotals"
    )
    operations = {one["operation"]: one for one in told["operations"]}

    assert operations["start"]["reads"] == ["Invoice"]
    assert operations["start"]["location"].startswith(
        "tests/entrypoints/test_architecture_view.py:"
    )
    use_cases = architecture["contexts"]["billing"]["use_cases"]
    for operation, identity in (("start", "OpenReview"), ("approve", "ApproveInvoice")):
        assert operations[operation]["access"] == use_cases[f"billing.{identity}"]["access"]
    assert operations["approve"]["reads"] == []
    assert "access" not in told  # no gate lent to the whole interaction
    page = architecture_markdown(view)
    assert "- `start` (open (anyone)):" in page and "· reads Invoice" in page


def test_a_context_named_index_or_unfit_for_a_file_is_refused_before_writing(tmp_path):
    index = BoundedContext("index", log_after_execution=False)
    nested = BoundedContext("sales/retail", log_after_execution=False)
    twins = [
        BoundedContext("Sales", log_after_execution=False),
        BoundedContext("sales", log_after_execution=False),
    ]

    views = architecture_views(architecture_of([index]))
    assert views["composition"]["level"] == "composition"
    assert views["contexts"]["index"]["context"] == "index"
    device = BoundedContext("nul", log_after_execution=False)
    for buses, said in (
        ([index], "share one file"),
        ([nested], "no page can be named"),
        ([device], "no page can be named"),
        (twins, "share one file"),
    ):
        with pytest.raises(ProgrammingError, match=said):
            export_architecture_view(buses, tmp_path / "out")
        assert not (tmp_path / "out").exists()


def test_exporting_one_context_writes_its_page_and_the_composition_s(monkeypatch, tmp_path):
    billing, payments = composed(monkeypatch)

    export_architecture_view([billing, payments], tmp_path, "payments")

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "index.json",
        "index.md",
        "payments.json",
        "payments.md",
    ]
    with pytest.raises(ProgrammingError, match="no bounded context 'shipping'"):
        export_architecture_view([billing, payments], tmp_path / "none", "shipping")


def test_a_context_reached_but_not_mapped_still_has_its_node(monkeypatch):
    """Billing alone is mapped; its edge to payments still draws: every endpoint has an id."""
    billing, _ = composed(monkeypatch)

    page = architecture_markdown(architecture_view(architecture_of([billing])))

    assert 'c0["billing"] -->|calls| c1["payments"]' in page


def test_an_entity_counts_an_interaction_once_and_names_who_writes_it(monkeypatch):
    """Two operations of one interaction tagged with Invoice are one use case of it; the
    entity names every use case that writes it, tagged or not."""
    billing, payments = composed(monkeypatch)

    @billing.interaction
    @entity_tags(Invoice)
    class ReviewTotals(Interaction[NoteState]):
        @billing.interaction.operation
        def start(self, dto: OpenReview) -> None:
            self.state.text = "open"

        @billing.interaction.operation
        def approve(self, dto: ApproveInvoice) -> None:
            self.repository.save(Invoice(customer="approved"))

    invoice = next(
        one
        for one in architecture_view(architecture_of([billing, payments]), "billing")[
            "domain"
        ]["entities"]
        if one["entity"] == "Invoice"
    )

    assert invoice["use_cases"]["interaction"] == 1
    assert invoice["written_by"] == ["CommandIssueInvoice", "NoteOnInvoice", "ReviewTotals"]


def test_a_rule_on_another_context_s_entity_that_holds_inside_this_one_is_told_here(
    monkeypatch,
):
    """Billing's guard holds a rule on Invoice only inside Payments' `QueryPaidAmount`: Payments'
    page names it, with the entity and the context it sits on."""
    billing, payments = composed(monkeypatch)
    paid = payments.handlers()[QueryPaidAmount]
    access = AccessControl.of(billing)
    assert access is not None
    access.record_rule(
        Invoice,
        Condition(field="total", value=0, operator=Operator.GT),
        within=(paid,),
        name="what was paid",
    )

    within = architecture_view(architecture_of([billing, payments]), "payments")["access"][
        "row_access_only_inside"
    ]

    assert [
        (one["entity"], one["context"], one["rule"], one["only_inside"]) for one in within
    ] == [("Invoice", "billing", "what was paid", ["QueryPaidAmount"])]
    assert within[0]["declared_at"].startswith("tests/entrypoints/test_architecture_view.py:")
    page = architecture_markdown(
        architecture_view(architecture_of([billing, payments]), "payments")
    )
    assert "  - on Invoice (billing): «what was paid», every caller, only inside " in page


def test_an_entity_points_to_where_section_2_lists_an_interaction_it_is_tagged_with(
    monkeypatch,
):
    """Tagged with Bill and Line, the interaction is listed under Bill — its start writes
    nothing —, though its approve writes Line: Line points to Bill."""
    billing, payments = with_ledger(monkeypatch)

    @billing.interaction
    @entity_tags(Bill, Line)
    class ReviewLines(Interaction[NoteState]):
        @billing.interaction.operation
        def start(self, dto: OpenReview) -> None:
            self.state.text = "open"

        @billing.interaction.operation
        def approve(self, dto: ApproveInvoice) -> None:
            line = Line(amount=1)
            line.save()

    view = architecture_view(architecture_of([billing, payments]), "billing")
    line = next(one for one in view["domain"]["entities"] if one["entity"] == "Line")

    assert "ReviewLines" in [one["use_case"] for one in view["use_cases"]["Bill"]]
    assert line["use_cases_told_elsewhere"] == ["ReviewLines (under Bill)"]


def test_an_entity_names_the_writers_of_other_contexts_by_their_context(monkeypatch):
    """Payments' `CommandSettleLines` saves billing's Invoice: billing's page names it whole."""
    billing, payments = composed(monkeypatch)

    @payments.feature(CommandSettleLines)
    class Settle(Feature):
        def execute(self, dto: CommandSettleLines) -> None:
            invoice = Invoice(customer="settled")
            invoice.save()

    invoice = next(
        one
        for one in architecture_view(architecture_of([billing, payments]), "billing")[
            "domain"
        ]["entities"]
        if one["entity"] == "Invoice"
    )

    assert "payments.CommandSettleLines" in invoice["written_by"]
    assert "CommandIssueInvoice" in invoice["written_by"]


def test_a_rule_this_context_holds_on_another_context_s_entity_is_told_here(monkeypatch):
    """Billing's guard holds a rule on payments' Payment only inside billing's
    `QueryUnpaidInvoices`: the rule sits on billing's reference to Payment, and billing's
    page names it with the context that owns Payment."""
    billing, payments = composed(monkeypatch)
    access = AccessControl.of(billing)
    assert access is not None
    access.record_rule(
        Payment,
        Condition(field="amount", value=0),
        within=(billing.handlers()[QueryUnpaidInvoices],),
        name="paid only",
    )

    within = architecture_view(architecture_of([billing, payments]), "billing")["access"][
        "row_access_only_inside"
    ]

    assert ("Payment", "payments", "paid only", ["QueryUnpaidInvoices"]) in [
        (one["entity"], one["context"], one["rule"], one["only_inside"]) for one in within
    ]
