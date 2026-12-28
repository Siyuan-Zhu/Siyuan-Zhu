"""Private, conditional orchestration for an already approved spend policy.

This module cannot install policies or convert legacy ledgers. Provider observation
is metadata-only. Unknown handoffs are journaled privately and reconciled by reads.
Only a durably recorded definitive rejection permits a later, newly planned attempt.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
import time
from typing import Callable, Mapping

import httpx

from src.spend import ledger_fold
from src.state_store import (
    PublicationConflict, PublicationOutcomeUnknown, _FirestoreRestClient,
    _commit_documents,
)
from . import automatic_spend as accounting
from .owner_reasons import PROVIDER_UNREACHABLE_CODE
from .public_tariff_http import TRANSIENT_STATUSES, validate_retry_not_before
from .spend_guard import SpendBlocked

PROVIDER_RETRY_DELAY = timedelta(minutes=5)
# After this long a request to the store has either arrived or never will.
STUCK_AFTER = timedelta(minutes=15)
INSTAGRAM_PAUSES = (30, 90)  # seconds before each further free read, so a short outage costs no fresh posts


class TransientProviderRead(SpendBlocked):
    """No provider refused us, and at least one answered nothing usable. Nothing was written.

    Its message is the refusal's, so a caller that does not prove the read was zero-write reports the
    refusal exactly as before.
    """
    transient_code = PROVIDER_UNREACHABLE_CODE

    def __init__(self, *, not_before, observed_at):
        validate_retry_not_before(not_before.isoformat(), now=observed_at)
        super().__init__("Provider metadata or credential binding failed")
        self.retry_not_before = not_before.isoformat()


def _unreachable(fresh):
    """A request that got no answer, or a retryable status. An unreadable reply is not an outage, and
    Google answers a bad key with 400 and BFL a lack of credit with 402: those, and 401/403, are refusals."""
    return (fresh.get("status") == "unavailable"
            and (fresh.get("transport_error") is True or fresh.get("http_status") in TRANSIENT_STATUSES))


@dataclass
class MaintenanceResult:
    status: str
    operation: str
    month: str
    plan: dict = field(default_factory=dict, repr=False)

    def public_status(self):
        """Never return provider balances, account identities, holds, or errors."""
        return {"status": self.status, "operation": self.operation, "month": self.month}

    def instagram_closed(self):
        """The mark on the Instagram service that this check closed, or None."""
        after = self.plan.get("after") or self.plan.get("destination_after") or {}
        return after.get("providers", {}).get("apify", {}).get("unconfirmed")

    def owner_spend_notices(self):
        """Private notices for a future owner email; never public, logged or printed.

        A refreshed plan yields the notices of its new ledger; a handoff yields those of the frozen
        source and then the destination, de-duplicated by notice_id, so a last-day overrun is kept.
        """
        if self.status == "refreshed":
            return accounting.owner_spend_notices(self.plan["after"])
        if self.status == "handed_off":
            seen, notices = set(), []
            for key in ("source_after", "destination_after"):
                for notice in accounting.owner_spend_notices(self.plan[key]):
                    if notice["notice_id"] not in seen:
                        seen.add(notice["notice_id"])
                        notices.append(notice)
            return notices
        return []


MONTH = re.compile(r"\d{4}-\d{2}")


class _FoldedMonth:
    """What read() gives for a folded month: its plain form. It tells commit() to write the month back folded."""
    exists = True

    def __init__(self, snapshot, plain):
        self.update_time, self._plain = getattr(snapshot, "update_time", None), plain

    def to_dict(self):
        return copy.deepcopy(self._plain)


class PrivateFirestoreStore:
    """Fixed reviewed private target; no staging namespace or environment override."""
    def __init__(self, client=None):
        self.client = client or _FirestoreRestClient(
            accounting.TARGET["project_id"], accounting.TARGET["database_id"]
        )

    def read(self, document_id):
        if not re.fullmatch(r"(?:\d{4}-\d{2}|policy_[a-f0-9]{64}|handoff_\d{4}-\d{2}|price_repair_20261103|apify_build_repair_20261106|price_repair_20261113|spend_successor_20261122|spend_rollback_20261122|spend_successor_20261125|spend_rollback_20261125|spend_successor_20261128|spend_rollback_20261128|spend_successor_20261128_cushion|spend_rollback_20261128_cushion|spend_successor_december_2026|spend_rollback_december_2026|spend_successor_20261210|spend_rollback_20261210|spend_successor_2027|spend_rollback_2027|spend_successor_20261220_ceiling)", document_id):
            raise SpendBlocked("Unapproved private spend document")
        snapshot = self.client.collection("spend_control").document(document_id).get()
        if not MONTH.fullmatch(document_id) or not snapshot.exists:
            return snapshot
        stored = snapshot.to_dict()
        try:
            plain = ledger_fold.unfold(stored)
        except ledger_fold.LedgerUnreadable:
            raise SpendBlocked("Shared spend ledger unavailable or unprovisioned",
                               provider_error_type="LedgerUnreadable") from None
        return _FoldedMonth(snapshot, plain) if ledger_fold.is_folded(stored) else snapshot

    def commit(self, writes):
        """Write each month in the form in which it was read; a new month takes the form of the one it comes from."""
        source_folded = any(isinstance(snapshot, _FoldedMonth) for _key, _value, snapshot in writes)

        def stored(key, value, snapshot):
            new = MONTH.fullmatch(key) and not snapshot.exists
            return ledger_fold.fold(value) if isinstance(snapshot, _FoldedMonth) or (new and source_folded) else value
        _commit_documents(self.client, [("spend_control", key, stored(key, value, snapshot), snapshot)
                                       for key, value, snapshot in writes])


def observe_provider_metadata(policy, env: Mapping[str, str], now, *, spare_instagram=False,
                              pauses=INSTAGRAM_PAUSES):
    """Authenticate metadata reads; never call inference, Actors, or image generation.

    Published-validity contracts remain the original approved policy facts. Dynamic
    Apify prices come from actor metadata. BFL's exact public structured tariff is
    independently normalized. Unsupported modes fail closed without restamping
    the original policy or inferring a future price guarantee.

    With `spare_instagram`, Apify is asked again after each of `pauses` while it can't be reached. An answer that
    still fails is reported as it is, and prepare_refresh closes that provider.
    """
    from scripts.provider_preflight import APIFY_ACTOR, APIFY_BASE, run_preflight

    models = sorted({operation.split(":", 1)[1]
                     for operation in policy["providers"]["gemini"]["account"]["operation_caps_usd"]})
    private_env = {name: env[name] for name in (
        "GEMINI_API_KEY", "BFL_API_KEY", "APIFY_TOKEN", "APIFY_API_TOKEN", "APIFY_INSTAGRAM_BUILD"
    ) if name in env}
    # The anchor build (the ledger's last good build, else the reviewed pin; maintain_spend_control passes its
    # inspection_policy) and its immutable ID, never an ambient override. Without one only the latest build is read.
    from .automatic_spend import apify_pin
    anchor = apify_pin(policy['providers']['apify'])
    private_env.pop('APIFY_INSTAGRAM_BUILD', None)
    if anchor is not None:
        configured = str(env.get('APIFY_INSTAGRAM_BUILD', '') or '').strip()
        if configured and configured != anchor[0]:
            raise SpendBlocked('APIFY_INSTAGRAM_BUILD differs from the approved policy pin')
        private_env['APIFY_INSTAGRAM_BUILD'], private_env['APIFY_INSTAGRAM_BUILD_ID'] = anchor
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        report = run_preflight(client, private_env, now=now, required_models=models)
    # A known authentication/configuration failure must not be hidden by a later
    # transient anonymous pricing read. Reuse the refresh validator's exact gate.
    # A re-bindable provider's token is bound to the ledger by prepare_refresh, after
    # its account identity is verified; the policy keeps only its first fingerprint.
    from .automatic_spend import REBINDABLE_CREDENTIALS, gemini_metadata_verified
    unreachable = False
    for name, pinned in policy["providers"].items():
        fresh = report.get(name, {})
        # A missing model that serves only an optional operation disables it in the refresh.
        verified = (gemini_metadata_verified(fresh, pinned["account"]["operation_caps_usd"]) if name == "gemini"
                    else fresh.get("status") == "metadata_verified")
        if spare_instagram and name == "apify" and not verified:
            continue
        key_differs = (name not in REBINDABLE_CREDENTIALS and
                fresh.get("credential_fingerprint") != pinned["account"]["credential_fingerprint"])
        if _unreachable(fresh) and not (key_differs and fresh.get("credential_fingerprint") is not None):
            unreachable = True  # nothing was learned about this provider; the others are still checked
            continue
        if not verified or key_differs:
            raise SpendBlocked("Provider metadata or credential binding failed")
    if unreachable:
        raise TransientProviderRead(not_before=(now + PROVIDER_RETRY_DELAY).astimezone(timezone.utc),
                                    observed_at=now)
    if pauses and _unreachable(report.get("apify", {})):
        time.sleep(pauses[0])
        return observe_provider_metadata(policy, env, now, spare_instagram=True, pauses=pauses[1:])
    report["price_snapshots"] = {}
    for name, pinned in policy["providers"].items():
        mode = pinned.get("price_evidence_mode", "dynamic_snapshot")
        if mode == "published_validity":
            continue  # The pure policy validator checks the original contract.
        if name == "bfl":
            from .bfl_tariff import observe_bfl_flux3_tariff
            with httpx.Client(timeout=20, follow_redirects=False) as public_client:
                report["price_snapshots"][name] = observe_bfl_flux3_tariff(public_client, now=now)
            continue
        if name == "gemini":
            from .gemini_tariff import observe_gemini_tariff
            with httpx.Client(timeout=20, follow_redirects=False) as public_client:
                report["price_snapshots"][name] = observe_gemini_tariff(public_client, now=now)
            continue
        if name != "apify":
            raise SpendBlocked("Dynamic provider price observation is unavailable")
        if spare_instagram and (report.get(name, {}).get("status") != "metadata_verified"
                                or "pricing" not in report[name]):
            continue
        url = APIFY_BASE + "/actors/" + APIFY_ACTOR
        if pinned["price_source_url"] != url or report.get(name, {}).get("status") != "metadata_verified":
            raise SpendBlocked("Authenticated actor tariff observation unavailable")
        report["price_snapshots"][name] = {
            "source_url": url, "sha256": accounting.digest(report[name]["pricing"]),
            "observed_at": report["observed_at"],
        }
    return report


def _data(snapshot):
    return snapshot.to_dict() if snapshot.exists else None


def _known_write(store, document_id, after, snapshot):
    """One dispatch, then readback on unknown acknowledgement; never retry write."""
    try:
        store.commit([(document_id, after, snapshot)])
    except PublicationOutcomeUnknown:
        if _data(store.read(document_id)) != after:
            raise SpendBlocked("Private maintenance outcome unknown; reconciliation required") from None


def _complete_intent(store, intent_id, snapshot, intent):
    if _data(snapshot) != intent:
        raise SpendBlocked("Handoff intent changed before completion")
    completed = dict(intent, status="complete")
    _known_write(store, intent_id, completed, snapshot)


def _rejected_history(intent):
    history = copy.deepcopy(intent.get("rejected_plan_history", []))
    has_history = "rejected_plan_history" in intent or "rejected_plan_history_sha256" in intent
    if not isinstance(history, list) or (has_history and
            intent.get("rejected_plan_history_sha256") != accounting.digest(history)):
        raise SpendBlocked("Handoff rejection history requires reconciliation")
    return history


def _record_definitive_rejection(store, intent_id, intent, now, reason="canonical_precondition_conflict"):
    """Persist a proved noncommit before allowing any later fresh plan."""
    snapshot = store.read(intent_id)
    if _data(snapshot) != intent:
        raise SpendBlocked("Handoff intent changed before rejection was recorded")
    plan = intent["plan"]
    history = _rejected_history(intent)
    history.append({"handoff_id": plan["handoff_id"], "plan_sha256": plan["plan_sha256"],
        "source_identity": copy.deepcopy(plan["source_identity"]),
        "source_before_sha256": plan["source_before_sha256"],
        "rejected_at": now.isoformat(), "reason": reason})
    rejected = dict(intent, status="known_rejected", rejected_plan_history=history,
                    rejected_plan_history_sha256=accounting.digest(history))
    _known_write(store, intent_id, rejected, snapshot)


def _reconcile_pending(store, intent_id, intent_snapshot, *, apply):
    intent = _data(intent_snapshot)
    plan = intent.get("plan") if isinstance(intent, dict) else None
    if not isinstance(plan, dict) or intent.get("status") != "pending":
        raise SpendBlocked("Invalid private handoff intent")
    accounting.verify_handoff_plan(plan)
    month = accounting.handoff_destination_month(plan)
    source = store.read(plan["source_identity"]["document_id"])
    destination = store.read(month)
    accounting.reconcile_month_handoff(plan, _data(source), _data(destination))
    if apply:
        _complete_intent(store, intent_id, intent_snapshot, intent)
    return MaintenanceResult("reconciled" if apply else "reconciliation_ready", "handoff", month, plan)


def free_stuck_month(store, *, expected_policy_sha, now, apply=False):
    """Mark a change of month that never reached the store as rejected, so that the next start plans it afresh.

    maintain_spend_control never sends a pending handoff twice. When the batch was lost on its way, every later start stops there.
    The proof that it was lost: the note is old enough, the old month still has the revision and content the plan was made from, and
    the new month doesn't exist. This writes the note only, never a ledger. The owner starts it, through scripts/owner_repair.py.
    """
    now = accounting._time(now)
    month = now.strftime("%Y-%m")
    intent_id = "handoff_" + month
    note = store.read(intent_id)
    intent = _data(note)
    if intent is None or intent.get("status") != "pending":
        raise SpendBlocked("No change of month is stuck")
    plan = intent.get("plan")
    if not isinstance(plan, dict) or intent.get("policy_sha256") != expected_policy_sha:
        raise SpendBlocked("Invalid private handoff intent")
    accounting.verify_handoff_plan(plan)
    if now - accounting._time(note.update_time) < STUCK_AFTER:
        raise SpendBlocked("The change of month may still be on its way")
    identity = plan["source_identity"]
    source = store.read(identity["document_id"])
    if (accounting.handoff_destination_month(plan) != month or store.read(month).exists
            or accounting._time(source.update_time) != accounting._time(identity["update_time"])
            or accounting.digest(_data(source)) != plan["source_before_sha256"]):
        raise SpendBlocked("The store changed since the change of month was planned")
    if apply:
        _record_definitive_rejection(store, intent_id, intent, now, reason="proved_never_applied")
    return plan


# Reviewed one-time policy successors, in the order they were applied.
SUCCESSOR_RECEIPT_ID = "spend_successor_20261122"
ROLLBACK_RECEIPT_ID = "spend_rollback_20261122"
NEON_SUCCESSOR_RECEIPT_ID = "spend_successor_20261125"
NEON_ROLLBACK_RECEIPT_ID = "spend_rollback_20261125"
APIFY_SUCCESSOR_RECEIPT_ID = "spend_successor_20261128"
APIFY_ROLLBACK_RECEIPT_ID = "spend_rollback_20261128"
APIFY_CUSHION_RECEIPT_ID = "spend_successor_20261128_cushion"
APIFY_CUSHION_ROLLBACK_RECEIPT_ID = "spend_rollback_20261128_cushion"
DECEMBER_SUCCESSOR_RECEIPT_ID = "spend_successor_december_2026"
DECEMBER_ROLLBACK_RECEIPT_ID = "spend_rollback_december_2026"
LAST_GOOD_SUCCESSOR_RECEIPT_ID = "spend_successor_20261210"
LAST_GOOD_ROLLBACK_RECEIPT_ID = "spend_rollback_20261210"
SUCCESSOR_2027_RECEIPT_ID = "spend_successor_2027"
SUCCESSOR_2027_ROLLBACK_RECEIPT_ID = "spend_rollback_2027"
CEILING_SUCCESSOR_RECEIPT_ID = "spend_successor_20261220_ceiling"
POLICY_REPAIR_RECEIPTS = ("price_repair_20261103", "apify_build_repair_20261106", "price_repair_20261113",
                          SUCCESSOR_RECEIPT_ID, ROLLBACK_RECEIPT_ID,
                          NEON_SUCCESSOR_RECEIPT_ID, NEON_ROLLBACK_RECEIPT_ID,
                          APIFY_SUCCESSOR_RECEIPT_ID, APIFY_ROLLBACK_RECEIPT_ID,
                          APIFY_CUSHION_RECEIPT_ID, APIFY_CUSHION_ROLLBACK_RECEIPT_ID,
                          DECEMBER_SUCCESSOR_RECEIPT_ID, DECEMBER_ROLLBACK_RECEIPT_ID,
                          LAST_GOOD_SUCCESSOR_RECEIPT_ID, LAST_GOOD_ROLLBACK_RECEIPT_ID,
                          SUCCESSOR_2027_RECEIPT_ID, SUCCESSOR_2027_ROLLBACK_RECEIPT_ID,
                          CEILING_SUCCESSOR_RECEIPT_ID)


def _successor_policy(store, policy_sha, month):
    """Follow exact same-month repair receipts from a handoff's policy identity."""
    current = policy_sha
    for receipt_id in POLICY_REPAIR_RECEIPTS:
        receipt = _data(store.read(receipt_id)) or {}
        if receipt.get("month") == month and receipt.get("old_policy_sha256") == current:
            current = receipt.get("new_policy_sha256")
    return current


def maintain_spend_control(store, *, expected_policy_sha, observer: Callable,
                           now=None, apply=False, spare_instagram=False):
    """Plan or execute one refresh/handoff of preinstalled schema-3 accounting.

    `observer(policy, now)` is an authenticated metadata-only dependency. It is
    invoked only after exact policy and ledger approval checks. Conflicts reject
    this invocation; a caller must not loop/redispatch an ambiguous transaction.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or not re.fullmatch(r"[a-f0-9]{64}", expected_policy_sha or ""):
        raise SpendBlocked("A pinned approved policy digest and UTC-compatible clock are required")
    now = now.astimezone(timezone.utc)
    month = now.strftime("%Y-%m")
    policy_snapshot = store.read("policy_" + expected_policy_sha)
    policy = _data(policy_snapshot)
    if not isinstance(policy, dict):
        raise SpendBlocked("Approved automatic policy is not installed")
    accounting.validate_policy(policy, expected_policy_sha, now)
    current = store.read(month)
    intent_id = "handoff_" + month
    intent_snapshot = store.read(intent_id)
    intent = _data(intent_snapshot)
    rejection_history = []
    if intent is not None:
        if intent.get("policy_sha256") != expected_policy_sha:
            # A completed rollover keeps its historical policy identity. Exact
            # atomic successor receipts, applied in reviewed order, prove
            # continuity; never rewrite the old handoff or its financial records.
            if (intent.get("status") != "complete"
                    or _successor_policy(store, intent.get("policy_sha256"), month) != expected_policy_sha):
                raise SpendBlocked("Handoff belongs to another approved policy")
        if intent.get("status") == "pending":
            return _reconcile_pending(store, intent_id, intent_snapshot, apply=apply)
        if intent.get("status") == "known_rejected":
            plan = intent.get("plan")
            if not isinstance(plan, dict) or current.exists:
                raise SpendBlocked("Rejected handoff state requires reconciliation")
            # Check the recorded plan digest, without treating it as a committed
            # canonical state. The replacement below uses fresh reads/metadata.
            accounting.verify_handoff_plan(plan)
            rejection_history = _rejected_history(intent)
            if not rejection_history or rejection_history[-1].get("plan_sha256") != plan["plan_sha256"]:
                raise SpendBlocked("Handoff rejection evidence is incomplete")
        elif intent.get("status") != "complete" or not current.exists:
            raise SpendBlocked("Handoff state requires reconciliation")
        elif (_data(current).get("automatic_handoff_id") != intent.get("plan", {}).get("handoff_id")):
            raise SpendBlocked("Current ledger does not match its completed handoff")
    if current.exists:
        ledger = _data(current)
        if ledger.get("month") != month:
            raise SpendBlocked("Current ledger month mismatch")
        _require_active_approval(ledger, expected_policy_sha)
        observation = observer(accounting.inspection_policy(policy, ledger), now)
        plan = accounting.prepare_refresh(ledger, policy, observation,
                expected_policy_sha=expected_policy_sha, now=now, spare_instagram=spare_instagram)
        if plan["before_sha256"] != accounting.digest(ledger):
            raise SpendBlocked("Refresh plan lost its source revision")
        if apply:
            _known_write(store, month, plan["after"], current)
        return MaintenanceResult("refreshed" if apply else "planned", "refresh", month, plan)
    previous = (now.replace(day=1)-timedelta(days=1)).strftime("%Y-%m")
    source_snapshot = store.read(previous)
    source = _data(source_snapshot)
    if not isinstance(source, dict):
        raise SpendBlocked("Approved prior ledger is missing; initial provisioning is separate")
    _require_active_approval(source, expected_policy_sha)
    revision = getattr(source_snapshot, "update_time", None)
    if not revision:
        raise SpendBlocked("Exact source revision required")
    identity = dict(accounting.TARGET, document_id=previous,
                    update_time=revision.isoformat() if hasattr(revision, "isoformat") else str(revision))
    observation = observer(accounting.inspection_policy(policy, source), now)
    plan = accounting.prepare_month_handoff(source, policy, observation,
            expected_policy_sha=expected_policy_sha, source_identity=identity, now=now,
            spare_instagram=spare_instagram)
    if not apply:
        return MaintenanceResult("planned", "handoff", month, plan)
    # The intent keeps the plan's digests, not its payloads: it must fit one Firestore document.
    intent = {"schema_version": 1, "status": "pending", "policy_sha256": expected_policy_sha,
              "plan": accounting.handoff_intent_record(plan)}
    if rejection_history:
        intent.update(rejected_plan_history=rejection_history,
                      rejected_plan_history_sha256=accounting.digest(rejection_history))
    _known_write(store, intent_id, intent, intent_snapshot)
    # A pending intent is never redispatched. A definitive rejection is recorded
    # separately and permits only a later fresh-source/fresh-metadata attempt.
    try:
        store.commit([(previous, plan["source_after"], source_snapshot),
                      (month, plan["destination_after"], current)])
    except PublicationOutcomeUnknown:
        pass  # Determine ownership only by exact canonical readback below.
    except PublicationConflict:
        _record_definitive_rejection(store, intent_id, intent, now)
        raise  # No blind retry of this batch, even after a proved rejection.
    accounting.reconcile_month_handoff(plan, _data(store.read(previous)), _data(store.read(month)))
    _complete_intent(store, intent_id, store.read(intent_id), intent)
    return MaintenanceResult("handed_off", "handoff", month, plan)


def _require_active_approval(ledger, expected_policy_sha):
    if (ledger.get("schema_version") != 3 or ledger.get("automatic_accounting_version") != 1
            or ledger.get("automatic_policy_sha256") != expected_policy_sha
            or ledger.get("closed_for_rollover") or ledger.get("reconciliation_required")):
        raise SpendBlocked("Legacy, frozen, or unapproved ledger requires separate review")
