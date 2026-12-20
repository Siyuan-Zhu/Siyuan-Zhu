"""Pure builders for the successor spend policy and its ledger projection.

No I/O and no printing: callers install, print and roll back. Nothing here deletes a
top-level field, because the Firestore commit only writes the top-level keys of the document it
is given; a nested key is removed by rewriting its whole top-level field.
"""
import copy
import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from .automatic_spend import APPROVED_CASH_CEILING_USD, CASH_CEILING_USD, _time
from .spend_guard import (money, EMBEDDING_2_DIMENSIONS, EMBEDDING_2_OPERATION, GEMINI_4, GEMINI_38_2026_TARIFF,
                          GEMINI_38_2027_TARIFF, GEMINI_38_TARIFFS, HYDROGEN_MODEL, HYDROGEN_OPERATION,
                          HYDROGEN_OUTPUT_TOKENS, NEON_MODEL, NEON_OPERATION, NEON_OUTPUT_TOKENS)

INSTALLED_POLICY_SHA256 = "e664ccce9873b17fedaa7eda48e7c928be7540fd3db6c7d99168a125045a661f"
# The Hydrogen successor installed on 22 Nov: the base the Neon successor adds to.
NEON_BASE_POLICY_SHA256 = "6657e657bd261d5a76ffd939d16f0dc1b817e847bfa50a3ce1f39881d102cc96"
FLASH_OPERATION = "generate_content:gemini-3.8-flash"
EMBEDDING_001_OPERATION = "embed_content:gemini-embedding-001"

REDACTED_KEYS = frozenset({"billing_account_id", "credential_fingerprint", "account_id",
                           "account_fingerprint", "approval_reference", "reference",
                           "verification_reference"})


def _gemini4_cap_usd(model: str, max_output_tokens: int) -> str:
    """The exact per-call cap: a full 65536-token input window plus the whole output allowance."""
    terms = GEMINI_4[model]
    total = (Decimal(65536) * Decimal(terms.input_usd_per_million)
             + Decimal(max_output_tokens) * Decimal(terms.output_usd_per_million))
    return format(total / Decimal(1000000), "f")


def hydrogen_cap_usd(max_output_tokens: int) -> str:
    return _gemini4_cap_usd(HYDROGEN_MODEL, max_output_tokens)


def neon_cap_usd(max_output_tokens: int) -> str:
    return _gemini4_cap_usd(NEON_MODEL, max_output_tokens)


HYDROGEN_BUILD_THINKING_LEVELS = ("high", "medium")
NEON_BUILD_THINKING_LEVELS = ("high", "medium")
EMBEDDING_2_INPUT_USD_PER_MILLION = "0.20"


def embedding2_operation(embedding_001_limits: dict) -> tuple[str, str, dict]:
    """Embedding-001's installed limits at the embedding-2 text rate; cap is the full input window."""
    limits = copy.deepcopy(embedding_001_limits)
    limits.update(input_token_usd_per_million=EMBEDDING_2_INPUT_USD_PER_MILLION,
                  output_dimensionality=EMBEDDING_2_DIMENSIONS)
    cap = Decimal(limits["max_input_tokens"]) * Decimal(EMBEDDING_2_INPUT_USD_PER_MILLION) / 10**6
    return EMBEDDING_2_OPERATION, format(cap, "f"), limits


def _check_gemini4_inputs(name, ladder, levels, model_version, tokens_per_image, max_output_tokens, thinking_level):
    if not isinstance(model_version, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", model_version):
        raise RuntimeError(f"{name} model version is malformed")
    if type(tokens_per_image) is not int or not 1 <= tokens_per_image <= 4096:
        raise RuntimeError(f"{name} tokens per image must be an integer from 1 to 4096")
    if type(max_output_tokens) is not int or max_output_tokens not in ladder:
        raise RuntimeError(f"{name} max output tokens must be one of 4000, 6000, 8000, 10000, 15000")
    if type(thinking_level) is not str or thinking_level not in levels:
        raise RuntimeError(f"{name} thinking level must be high or medium")


def _check_inputs(model_version, tokens_per_image, max_output_tokens, thinking_level):
    _check_gemini4_inputs("Hydrogen", HYDROGEN_OUTPUT_TOKENS, HYDROGEN_BUILD_THINKING_LEVELS,
                          model_version, tokens_per_image, max_output_tokens, thinking_level)


def _check_neon_inputs(model_version, tokens_per_image, max_output_tokens, thinking_level):
    _check_gemini4_inputs("Neon", NEON_OUTPUT_TOKENS, NEON_BUILD_THINKING_LEVELS,
                          model_version, tokens_per_image, max_output_tokens, thinking_level)


def _gemini4_operation(model, flash_limits, model_version, tokens_per_image, max_output_tokens, thinking_level):
    """Flash's installed limits at the model's exact rates, output cap, thinking level and pinned version."""
    terms = GEMINI_4[model]
    limits = copy.deepcopy(flash_limits)
    limits.update(input_token_usd_per_million=terms.input_usd_per_million,
                  output_token_usd_per_million=terms.output_usd_per_million,
                  max_output_tokens=max_output_tokens, thinking_level=thinking_level,
                  image_tokens_per_image=tokens_per_image,
                  allowed_response_model_versions=[model_version])
    return "generate_content:" + model, _gemini4_cap_usd(model, max_output_tokens), limits


def hydrogen_operation(flash_limits: dict, *, model_version: str, tokens_per_image: int,
                       max_output_tokens: int, thinking_level: str) -> tuple[str, str, dict]:
    _check_inputs(model_version, tokens_per_image, max_output_tokens, thinking_level)
    return _gemini4_operation(HYDROGEN_MODEL, flash_limits, model_version, tokens_per_image,
                              max_output_tokens, thinking_level)


def neon_operation(flash_limits: dict, *, model_version: str, tokens_per_image: int,
                   max_output_tokens: int, thinking_level: str) -> tuple[str, str, dict]:
    _check_neon_inputs(model_version, tokens_per_image, max_output_tokens, thinking_level)
    return _gemini4_operation(NEON_MODEL, flash_limits, model_version, tokens_per_image,
                              max_output_tokens, thinking_level)


def build_successor(installed: dict, *, hydrogen_model_version: str, hydrogen_tokens_per_image: int,
                    hydrogen_max_output_tokens: int, hydrogen_thinking_level: str,
                    tariff_sha256: str, include_embedding_2: bool = False) -> dict:
    _check_inputs(hydrogen_model_version, hydrogen_tokens_per_image, hydrogen_max_output_tokens,
                  hydrogen_thinking_level)
    if not isinstance(tariff_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", tariff_sha256):
        raise RuntimeError("Tariff digest must be 64 lowercase hex characters")
    gemini = installed["providers"]["gemini"]
    account = gemini["account"]
    if (HYDROGEN_OPERATION in account.get("request_limits", {})
            or HYDROGEN_OPERATION in account.get("operation_caps_usd", {})):
        raise RuntimeError("Installed policy already has the Hydrogen operation")
    flash = account.get("request_limits", {}).get(FLASH_OPERATION)
    if not isinstance(flash, dict):
        raise RuntimeError("Installed policy has no Flash limits to derive Hydrogen from")
    added = [hydrogen_operation(flash, model_version=hydrogen_model_version,
                                tokens_per_image=hydrogen_tokens_per_image,
                                max_output_tokens=hydrogen_max_output_tokens,
                                thinking_level=hydrogen_thinking_level)]
    if include_embedding_2:
        if (EMBEDDING_2_OPERATION in account.get("request_limits", {})
                or EMBEDDING_2_OPERATION in account.get("operation_caps_usd", {})):
            raise RuntimeError("Installed policy already has the embedding-2 operation")
        embedding_001 = account.get("request_limits", {}).get(EMBEDDING_001_OPERATION)
        if not isinstance(embedding_001, dict):
            raise RuntimeError("Installed policy has no embedding-001 limits to derive embedding-2 from")
        added.append(embedding2_operation(embedding_001))
    successor = copy.deepcopy(installed)
    new = successor["providers"]["gemini"]
    for operation, cap, limits in added:
        new["account"]["operation_caps_usd"][operation] = cap
        new["account"]["request_limits"][operation] = limits
    new["price_snapshot_sha256"] = tariff_sha256
    return successor


def build_neon_successor(installed: dict, *, neon_model_version: str, neon_tokens_per_image: int,
                         neon_max_output_tokens: int, neon_thinking_level: str, tariff_sha256: str) -> dict:
    """The installed policy plus generate_content:gemini-4-neon and the observed tariff digest; nothing else."""
    _check_neon_inputs(neon_model_version, neon_tokens_per_image, neon_max_output_tokens, neon_thinking_level)
    if not isinstance(tariff_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", tariff_sha256):
        raise RuntimeError("Tariff digest must be 64 lowercase hex characters")
    account = installed["providers"]["gemini"]["account"]
    if (NEON_OPERATION in account.get("request_limits", {})
            or NEON_OPERATION in account.get("operation_caps_usd", {})):
        raise RuntimeError("Installed policy already has the Neon operation")
    flash = account.get("request_limits", {}).get(FLASH_OPERATION)
    if not isinstance(flash, dict):
        raise RuntimeError("Installed policy has no Flash limits to derive Neon from")
    operation, cap, limits = neon_operation(flash, model_version=neon_model_version,
                                            tokens_per_image=neon_tokens_per_image,
                                            max_output_tokens=neon_max_output_tokens,
                                            thinking_level=neon_thinking_level)
    successor = copy.deepcopy(installed)
    new = successor["providers"]["gemini"]
    new["account"]["operation_caps_usd"][operation] = cap
    new["account"]["request_limits"][operation] = limits
    new["price_snapshot_sha256"] = tariff_sha256
    return successor


def _project_ledger(ledger: dict, policy: dict, policy_sha: str) -> dict:
    result = copy.deepcopy(ledger)
    account = policy["providers"]["gemini"]["account"]
    result["automatic_policy_sha256"] = policy_sha
    target = result["providers"]["gemini"]
    target["operation_caps_usd"] = copy.deepcopy(account["operation_caps_usd"])
    target["request_limits"] = copy.deepcopy(account["request_limits"])
    return result


def successor_ledger(ledger: dict, policy: dict, policy_sha: str) -> dict:
    return _project_ledger(ledger, policy, policy_sha)


def rollback_ledger(ledger: dict, old_policy: dict, old_sha: str) -> dict:
    return _project_ledger(ledger, old_policy, old_sha)


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "[redacted]" if k in REDACTED_KEYS else _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _show(path: str, value: Any) -> str:
    if REDACTED_KEYS.intersection(path.split(".")):
        return "[redacted]"
    return json.dumps(_redact(value), sort_keys=True, separators=(",", ":"))


def _walk(before: Any, after: Any, path: str, out: list) -> None:
    if before == after:
        return
    last = path.rsplit(".", 1)[-1] if path else ""
    if last == "reservations":
        count = len(after) if isinstance(after, (dict, list)) else 0
        out.append(f"~ {path} ({count} records)")
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            sub = f"{path}.{key}" if path else str(key)
            if key not in after:
                out.append(f"- {sub}")
            elif key not in before:
                if key == "reservations":
                    out.append(f"~ {sub} ({len(after[key]) if isinstance(after[key], (dict, list)) else 0} records)")
                else:
                    out.append(f"+ {sub} = {_show(sub, after[key])}")
            else:
                _walk(before[key], after[key], sub, out)
        return
    out.append(f"~ {path}: {_show(path, before)} -> {_show(path, after)}")


def field_diff(before: Any, after: Any) -> list[str]:
    out: list[str] = []
    _walk(before, after, "", out)
    return sorted(out)


def assert_no_hold_in_flight(ledger: dict, *, now: datetime, duration_seconds: int) -> None:
    cutoff = now - timedelta(seconds=duration_seconds)
    for record in (ledger.get("reservations") or {}).values():
        if record.get("status") == "settled":
            continue
        began = _time(record["created_at"])
        if record.get("submitted_at"):
            began = max(began, _time(record["submitted_at"]))
        if began > cutoff:
            raise RuntimeError("A reservation may still be in flight; retry after the request duration")


# The Neon successor installed on 25 Nov: the base the Apify newest-safe-build successor changes.
APIFY_BASE_POLICY_SHA256 = "25f5685bfd2b53eac7af18b521765ca558e8cda421ae0d3b254c81e4518366b8"


def build_apify_newest_safe_successor(installed: dict) -> dict:
    """The installed policy with the Apify build in newest_safe mode and no image-digest pin; nothing else.

    Apify stopped reporting build image digests on 2026-11-27; the build ID, schema and pricing pins stay.
    """
    apify = installed.get("providers", {}).get("apify")
    if not isinstance(apify, dict) or "actor_build" not in apify:
        raise RuntimeError("Installed policy has no Apify build pin")
    if apify.get("actor_build_mode", "pinned") != "pinned":
        raise RuntimeError("Installed policy already follows the newest safe Apify build")
    successor = copy.deepcopy(installed)
    successor["providers"]["apify"]["actor_build_mode"] = "newest_safe"
    successor["providers"]["apify"]["actor_image_digest"] = None
    return successor


def pointer_ledger(ledger: dict, policy_sha: str) -> dict:
    """The ledger with only its policy pointer moved (the Apify build fields live in the policy, not the ledger)."""
    result = copy.deepcopy(ledger)
    result["automatic_policy_sha256"] = policy_sha
    return result


# The newest-safe-build successor: the base the Apify price-cushion successor changes.
APIFY_CUSHION_BASE_POLICY_SHA256 = "eeecd6d8b21b65c0ddcf4b0e66a6c8be2e1fd053f83f1fbbfb318875dfa9d483"
# The Apify actor's price terms David approved, exactly as the provider check records them (read 27 Nov). Their
# digest is the installed actor_pricing_sha256; the successor refuses any other.
APIFY_APPROVED_PRICING_TERMS = {
    "event_prices_usd": {
        "music-data": {
            "BRONZE": "0.006",
            "DIAMOND": "0.002",
            "FREE": "0.007",
            "GOLD": "0.004",
            "PLATINUM": "0.003",
            "SILVER": "0.005"
        },
        "post": {
            "BRONZE": "0.0015",
            "DIAMOND": "0.0004",
            "FREE": "0.0017",
            "GOLD": "0.001",
            "PLATINUM": "0.0008",
            "SILVER": "0.0013"
        },
        "post-details": {
            "BRONZE": "0.0008",
            "DIAMOND": "0.0001",
            "FREE": "0.001",
            "GOLD": "0.0006",
            "PLATINUM": "0.0002",
            "SILVER": "0.0007"
        }
    },
    "minimum_run_charge_cap_usd": "0.005",
    "model": "PAY_PER_EVENT",
    "started_at": "2026-10-07T13:39:36.280Z"
}


def build_apify_price_cushion_successor(installed: dict, terms: dict = APIFY_APPROVED_PRICING_TERMS) -> dict:
    """The installed policy with the approved Apify price terms recorded beside their pin; nothing else.

    With the terms recorded, a refresh accepts a price up to 30% above them (automatic_spend.apify_price_review).
    """
    apify = installed.get("providers", {}).get("apify")
    if not isinstance(apify, dict) or "actor_pricing_sha256" not in apify:
        raise RuntimeError("Installed policy has no Apify pricing pin")
    if "actor_pricing_terms" in apify:
        raise RuntimeError("Installed policy already records approved Apify price terms")
    from .automatic_spend import digest
    if digest(terms) != apify["actor_pricing_sha256"]:
        raise RuntimeError("Approved Apify price terms do not match the installed pricing pin")
    successor = copy.deepcopy(installed)
    successor["providers"]["apify"]["actor_pricing_terms"] = copy.deepcopy(terms)
    return successor


# The Apify price-cushion successor: the base the December successor changes.
DECEMBER_BASE_POLICY_SHA256 = "46c2c5c18e348aedb3c22800a0014f5b16c1e3a20af6a639ba3e0a861931b410"
# The approval window of the 2027 Flash tariff, and so of the whole December successor.
DECEMBER_VALID_UNTIL = GEMINI_38_TARIFFS[GEMINI_38_2027_TARIFF]
DECEMBER_CASH_CEILING_USD = format(CASH_CEILING_USD, ".2f")
DECEMBER_APPROVAL_REFERENCE = "SIY-198: David approved the December spend policy spec, 2026-11-28 07:54 ET"
# What David reads on the Google AI Studio auto-reload settings after setting the monthly limit to 30 USD.
RELOAD_OBSERVATION_KEYS = frozenset({"observed_at", "reference", "monthly_auto_charge_limit_usd",
                                     "reload_amount_usd", "trigger_balance_usd"})


def flash_cap_usd(limits: dict, rates: tuple) -> str:
    """The exact Flash per-call cap: the full input window and the whole output allowance at these rates."""
    total = Decimal(limits["max_input_tokens"]) * rates[0] + Decimal(limits["max_output_tokens"]) * rates[1]
    return format((total / Decimal(1000000)).normalize(), "f")


def build_december_successor(installed: dict, *, tariff_sha256: str, reload_observation: dict,
                             approved_at: str) -> dict:
    """The installed policy at the 30 USD ceiling with 3.8 Flash at its 2027 rate, approved through 2027.

    Changes exactly: cash_ceiling_usd, valid_until, approved_at, approval_reference; the Gemini price
    validity and tariff digest; the reload attestation's observed fields; and the Flash rates, validity
    and cap. Every other provider, operation and limit stays byte-identical.
    """
    if not isinstance(tariff_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", tariff_sha256):
        raise RuntimeError("Tariff digest must be 64 lowercase hex characters")
    if not isinstance(reload_observation, dict) or set(reload_observation) != RELOAD_OBSERVATION_KEYS:
        raise RuntimeError("The reload observation needs exactly: " + ", ".join(sorted(RELOAD_OBSERVATION_KEYS)))
    if not _time(reload_observation["observed_at"]) <= _time(approved_at):
        raise RuntimeError("The reload observation must precede the approval")
    gemini = installed["providers"]["gemini"]
    if gemini.get("price_evidence_mode") != "dynamic_snapshot":
        raise RuntimeError("Installed Gemini pricing is not observed daily; a published validity cannot cover 2027")
    if not isinstance(gemini.get("bounded_auto_reload_attestation"), dict):
        raise RuntimeError("Installed policy has no bounded Gemini reload attestation")
    account = gemini["account"]
    flash = account.get("request_limits", {}).get(FLASH_OPERATION)
    if not isinstance(flash, dict):
        raise RuntimeError("Installed policy has no Flash limits")
    rates = (Decimal(flash["input_token_usd_per_million"]), Decimal(flash["output_token_usd_per_million"]))
    if rates != GEMINI_38_2026_TARIFF:
        raise RuntimeError("Installed Flash is not at the 2026 tariff")
    if Decimal(account["operation_caps_usd"][FLASH_OPERATION]) != Decimal(flash_cap_usd(flash, rates)):
        raise RuntimeError("Installed Flash cap is not its full input window and output allowance")
    successor = copy.deepcopy(installed)
    successor.update(cash_ceiling_usd=DECEMBER_CASH_CEILING_USD, valid_until=DECEMBER_VALID_UNTIL,
                     approved_at=approved_at, approval_reference=DECEMBER_APPROVAL_REFERENCE)
    new = successor["providers"]["gemini"]
    new.update(price_valid_until=DECEMBER_VALID_UNTIL, price_snapshot_sha256=tariff_sha256)
    new["bounded_auto_reload_attestation"].update(copy.deepcopy(reload_observation))
    limits = new["account"]["request_limits"][FLASH_OPERATION]
    limits.update(input_token_usd_per_million=format(GEMINI_38_2027_TARIFF[0], "f"),
                  output_token_usd_per_million=format(GEMINI_38_2027_TARIFF[1], "f"),
                  pricing_valid_until=DECEMBER_VALID_UNTIL)
    new["account"]["operation_caps_usd"][FLASH_OPERATION] = flash_cap_usd(limits, GEMINI_38_2027_TARIFF)
    return successor


def ceiling_ledger(ledger: dict, policy: dict, policy_sha: str) -> dict:
    """The Gemini projection plus the policy's cash ceiling: the ledger must equal both."""
    result = _project_ledger(ledger, policy, policy_sha)
    result["cash_ceiling_usd"] = policy["cash_ceiling_usd"]
    return result


CEILING_SUCCESSOR_FROM_USD = format(CASH_CEILING_USD, ".2f")
CEILING_SUCCESSOR_TO_USD = format(APPROVED_CASH_CEILING_USD, ".2f")


_OBSERVED_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def build_ceiling_successor(installed: dict, *, observed_limit_usd: str, observed_at: str, reference: str) -> dict:
    """The installed policy with cash_ceiling_usd raised from 30.00 to 40.00 and the reload attestation re-observed.

    With bounded reload the ceiling equals the attested monthly auto-charge limit, so the owner's observation of
    that limit (its value, when he saw it, his reference) replaces the attestation's. Changes exactly: the ceiling,
    approved_at (set to the observation time, which the attestation may not follow), and the attestation's limit,
    observed_at and reference. Everything else stays byte-identical.
    """
    if installed.get("cash_ceiling_usd") != CEILING_SUCCESSOR_FROM_USD:
        raise RuntimeError(f"Installed cash ceiling is not {CEILING_SUCCESSOR_FROM_USD}")
    attestation = installed.get("providers", {}).get("gemini", {}).get("bounded_auto_reload_attestation")
    if not isinstance(attestation, dict):
        raise RuntimeError("Installed policy has no bounded Gemini reload attestation")
    limit = money(observed_limit_usd)
    if limit != APPROVED_CASH_CEILING_USD:
        raise RuntimeError(f"The observed limit must be {CEILING_SUCCESSOR_TO_USD}")
    if not isinstance(observed_at, str) or not _OBSERVED_AT.fullmatch(observed_at):
        raise RuntimeError("observed_at must read like 2026-12-20T14:30:00Z")
    if not _time(observed_at) > _time(installed["approved_at"]):
        raise RuntimeError("The observation must follow the installed approval")
    if not isinstance(reference, str) or not 1 <= len(reference) <= 200 or not reference.isprintable():
        raise RuntimeError("The reference must be 1 to 200 printable characters")
    successor = copy.deepcopy(installed)
    successor.update(cash_ceiling_usd=CEILING_SUCCESSOR_TO_USD, approved_at=observed_at)
    successor["providers"]["gemini"]["bounded_auto_reload_attestation"].update(
        monthly_auto_charge_limit_usd=format(limit.normalize(), "f"), observed_at=observed_at, reference=reference)
    return successor


def assert_no_open_reservation(ledger: dict) -> None:
    """A hold opened before the December successor could never settle under it: its approval is later and
    the Flash limits differ. Every hold must settle first."""
    if any(record.get("status") != "settled" for record in (ledger.get("reservations") or {}).values()):
        raise RuntimeError("Open reservations must settle first; retry after the run")


def effective_until(policy: dict) -> dict:
    """When each provider's admission ends: the earlier of its price validity and the policy's."""
    return {name: min(item["price_valid_until"], policy["valid_until"], key=_time)
            for name, item in sorted(policy["providers"].items())}


# The December successor installed on 28 Nov, which is the base the last-good successor changes.
LAST_GOOD_BASE_POLICY_SHA256 = "58673dd8c4b92120ed4db8b192fef3bc534dd6dc02678606c52f01ae20c33197"
LAST_GOOD_REMOVED_KEYS = ("actor_build", "actor_build_id")
_BUILD_NUMBER = re.compile(r"\d+\.\d+\.\d+")
_BUILD_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def build_last_good_successor(installed: dict) -> dict:
    """The installed policy without the Apify build pin (actor_build, actor_build_id); nothing else.

    The build a run uses then comes from the ledger's providers.apify.last_good_build. The actor ID, schema,
    pricing pin and terms, account fingerprint, image digest, caps, ceilings, Gemini and BFL stay byte-identical.
    """
    apify = installed.get("providers", {}).get("apify")
    if not isinstance(apify, dict):
        raise RuntimeError("Installed policy has no Apify provider")
    if apify.get("actor_build_mode") != "newest_safe":
        raise RuntimeError("Installed policy does not follow the newest safe Apify build")
    if any(key not in apify for key in LAST_GOOD_REMOVED_KEYS):
        raise RuntimeError("Installed policy has no Apify build pin to remove")
    successor = copy.deepcopy(installed)
    for key in LAST_GOOD_REMOVED_KEYS:
        del successor["providers"]["apify"][key]
    return successor


def _proves_build(key: str, record: dict, build: str) -> bool:
    """A settled, unfrozen Apify reservation that started this build and carries its provider-settled receipt.

    The ledger keeps only the digest of the run evidence (buildNumber, status, ...), so the started build is read
    from submission_metadata.build; every poll of that run checked its buildNumber against it. A receipt that does
    carry its evidence must name the build and SUCCEEDED.
    """
    receipt = record.get("usage_receipt")
    if (record.get("status") != "settled" or record.get("provider") != "apify" or not isinstance(receipt, dict)
            or record.get("reconciliation_required") or record.get("usage_receipt_conflict")
            or not record.get("billing_reference") or "actual_gross_usd" not in record):
        return False
    if (receipt.get("provider") != "apify" or receipt.get("reservation_id") != key
            or receipt.get("accounting_basis") != "provider_settled_cost" or not receipt.get("observed_at")
            or not record.get("provider_request_id")
            or receipt.get("provider_request_id") != record.get("provider_request_id")
            or not re.fullmatch(r"[a-f0-9]{64}", str(receipt.get("evidence_sha256", "")))):
        return False
    evidence = receipt.get("evidence")
    if evidence is not None and (not isinstance(evidence, dict) or evidence.get("buildNumber") != build
                                 or evidence.get("status") != "SUCCEEDED"):
        return False
    return (record.get("submission_metadata") or {}).get("build") == build


def last_good_seed_choice(ledger: dict, *, moved_at: str) -> tuple:
    """(seed, source, proof_observed_at) for providers.apify.last_good_build.

    A valid pointer that a completed, accepted collection already moved is kept as it is ("ledger_pointer").
    Otherwise the seed is the resolved build, proven by a settled, billed run of it ("settled_run"). The ledger does
    not record whether that run's dataset was accepted, so the plan reports the source for the owner to confirm.
    """
    from .automatic_spend import last_good_build
    apify = (ledger.get("providers") or {}).get("apify")
    if isinstance(apify, dict) and "last_good_build" in apify:
        if last_good_build(apify) is None:
            raise RuntimeError("Ledger has a malformed last good Apify build")
        return copy.deepcopy(apify["last_good_build"]), "ledger_pointer", None
    seed, observed = _settled_run_seed(ledger, moved_at=moved_at)
    return seed, "settled_run", observed


def last_good_seed(ledger: dict, *, moved_at: str) -> dict:
    """The first providers.apify.last_good_build: the resolved build, proven by a settled run of it."""
    apify = (ledger.get("providers") or {}).get("apify")
    if isinstance(apify, dict) and "last_good_build" in apify:
        raise RuntimeError("Ledger already has a last good Apify build")
    return _settled_run_seed(ledger, moved_at=moved_at)[0]


def _settled_run_seed(ledger: dict, *, moved_at: str) -> tuple:
    """The resolved build, proven by the latest settled run of it (by receipt time, then reservation ID)."""
    from .automatic_spend import digest
    _time(moved_at)
    apify = (ledger.get("providers") or {}).get("apify")
    if not isinstance(apify, dict):
        raise RuntimeError("Ledger has no Apify account")
    number, build_id = apify.get("resolved_build"), apify.get("resolved_build_id")
    if not isinstance(number, str) or not _BUILD_NUMBER.fullmatch(number):
        raise RuntimeError("Ledger has no resolved Apify build number")
    if not isinstance(build_id, str) or not _BUILD_ID.fullmatch(build_id):
        raise RuntimeError("Ledger has no resolved Apify build ID")
    proofs = [(_time(record["usage_receipt"]["observed_at"]), key, record)
              for key, record in sorted((ledger.get("reservations") or {}).items())
              if isinstance(record, dict) and _proves_build(key, record, number)]
    if not proofs:
        raise RuntimeError("No settled Apify run proves the resolved build")
    _, _, record = max(proofs, key=lambda item: (item[0], item[1]))
    return ({"number": number, "id": build_id, "moved_at": moved_at, "previous_number": None,
             "previous_id": None, "evidence_sha256": digest(record["usage_receipt"])},
            record["usage_receipt"]["observed_at"])


def last_good_ledger(ledger: dict, policy_sha: str, seed: dict) -> dict:
    """The ledger with its policy pointer moved and the seed at providers.apify.last_good_build; nothing else."""
    result = pointer_ledger(ledger, policy_sha)
    result["providers"]["apify"]["last_good_build"] = copy.deepcopy(seed)
    return result


def last_good_rollback_ledger(ledger: dict, old_sha: str, *, keep_pointer: bool = False) -> dict:
    """The ledger back on the replaced policy.

    A seed the install wrote is removed with any history added since. A pointer that already existed before the
    install (keep_pointer) stays: the replaced policy runs with it too.
    """
    result = pointer_ledger(ledger, old_sha)
    if not keep_pointer:
        for key in ("last_good_build", "last_good_build_history"):
            result["providers"]["apify"].pop(key, None)
    return result
