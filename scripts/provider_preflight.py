#!/usr/bin/env python3
"""Inspect provider metadata and validate input, without actors or inference.

Only GET requests and Apify's schema-validation POST are permitted. This command
never provisions a spend ledger and cannot issue production launch approval.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

import httpx

APIFY_ACTOR = "apify~instagram-post-scraper"
APIFY_ACTOR_ID = "nH2AHrwxeTRJoN5hX"  # Public Actor identifier. gitleaks:allow
MAX_BUILD_INVENTORY_PAGES = 10
APIFY_BASE = "https://api.apify.com/v2"
MODEL_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class MetadataUnavailable(RuntimeError):
    def __init__(self, status=None, transport=False):
        self.status = status
        self.transport = transport  # the request itself got no answer; an unreadable reply does not


class PinnedBuildGone(MetadataUnavailable):
    """The pinned Apify build's own record answered 404: Apify deleted the build."""

    def __init__(self, observed_default=None, pinned_id=None):
        super().__init__(404)
        self.observed_default = observed_default
        self.pinned_id = pinned_id


class ApifyBuildMissing(RuntimeError):
    """The pinned build is gone and the actor has no usable latest build to use instead."""


def decimal_amount(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() and amount >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def iso_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except ValueError:
        return None


def safe_json(value, secrets):
    """Final defense after field allowlisting; no raw exception/body is printed."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): safe_json(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe_json(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[redacted]")
        value = re.sub(
            r"https?://[^\s\"<>]+\?[^\s\"<>]+", "[query-url-redacted]", value
        )
    return value


def request_json(client, method, url, **kwargs):
    """A fixed operation allowlist prevents accidental billable calls."""
    if method != "GET" and not (
        method == "POST" and url == f"{APIFY_BASE}/actors/{APIFY_ACTOR}/validate-input"
    ):
        raise MetadataUnavailable()
    try:
        response = client.request(method, url, **kwargs)
    except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
        # No answer: the network failed, the request timed out, or the peer broke the protocol. Our own malformed
        # request (LocalProtocolError, for example a token ending in whitespace), a bad URL or a proxy is not.
        raise MetadataUnavailable(transport=True) from None
    except Exception:
        raise MetadataUnavailable() from None
    try:
        if response.status_code >= 400:
            raise MetadataUnavailable(response.status_code)
        return json.loads(response.text, parse_float=Decimal)
    except MetadataUnavailable:
        raise
    except Exception:
        raise MetadataUnavailable() from None


def cycle_pair(value):
    if not isinstance(value, dict):
        return None
    start, end = iso_time(value.get("startAt")), iso_time(value.get("endAt"))
    if start is None or end is None or end <= start:
        return None
    return start, end


def inspect_apify_billing(user, usage, limits, now):
    plan = user.get("plan") or {}
    base_price = decimal_amount(plan.get("monthlyBasePriceUsd"))
    included = decimal_amount(plan.get("monthlyUsageCreditsUsd"))
    consumed = decimal_amount(usage.get("totalUsageCreditsUsdAfterVolumeDiscount"))
    current = limits.get("current") or {}
    limit_usage = decimal_amount(current.get("monthlyUsageUsd"))
    usage_cycle = cycle_pair(usage.get("usageCycle"))
    limit_cycle = cycle_pair(limits.get("monthlyUsageCycle"))
    cycle_matches = usage_cycle is not None and usage_cycle == limit_cycle
    cycle_active = cycle_matches and usage_cycle[0] <= now <= usage_cycle[1]
    usage_matches = consumed is not None and consumed == limit_usage
    known = bool(
        cycle_active
        and usage_matches
        and included is not None
        and base_price is not None
        and plan.get("isEnabled") is True
        and current.get("activeActorJobCount") == 0
    )
    return {
        "status": "verified_included_credit_snapshot" if known else "unknown",
        "plan": {
            key: plan.get(key)
            for key in (
                "id",
                "tier",
                "isEnabled",
                "monthlyBasePriceUsd",
                "monthlyUsageCreditsUsd",
                "usageDiscountPercent",
            )
        },
        "usage_cycle": {
            k: (usage.get("usageCycle") or {}).get(k) for k in ("startAt", "endAt")
        },
        "cycle_matches_limits": cycle_matches,
        "usage_matches_limits": usage_matches,
        "consumed_service_usage_usd": consumed,
        "remaining_included_credit_usd": (
            max(Decimal("0"), included - consumed) if known else None
        ),
        "credit_expires_at": usage["usageCycle"]["endAt"] if known else None,
        "modeled_usage_overage_usd": (
            max(Decimal("0"), consumed - included) if known else None
        ),
        "subscription_base_price_usd": base_price,
        "account_cash_invoice_verified": False,
        "active_actor_job_count": current.get("activeActorJobCount"),
        "account_usage_limit_usd": (limits.get("limits") or {}).get(
            "maxMonthlyUsageUsd"
        ),
        "note": "Included-credit snapshot only; excludes unverified promotions, tax, invoices and in-flight charges.",
    }


def _exact_apify_build(get, actor, configured_build, configured_build_id=None):
    """Resolve a numeric pin using documented IDs, never a mutable default tag.

    APIs: /actors/{actor}/builds (limit/offset/desc) lists buildNumber+ID;
    /actor-builds/{ID} returns its immutable actor/schema/image snapshot.
    https://docs.apify.com/api/v2/actors-builds-get
    https://docs.apify.com/api/v2/actor-build-get
    """

    def identifier(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)

    if actor.get("id") != APIFY_ACTOR_ID:
        raise MetadataUnavailable()
    try:
        default = get("/actors/" + APIFY_ACTOR + "/builds/default")
    except MetadataUnavailable:
        default = {}  # Optional diagnostics cannot invalidate a known exact ID.
    default_number = default.get("buildNumber")
    if not isinstance(default_number, str) or not re.fullmatch(
        r"\d+\.\d+\.\d+", default_number
    ):
        default_number = None
    candidates = set()
    if configured_build_id is not None:
        if not identifier(configured_build_id):
            raise MetadataUnavailable()
        candidates.add(configured_build_id)
    else:
        hints = [default] + list((actor.get("taggedBuilds") or {}).values())
        for hint in hints:
            if isinstance(hint, dict) and hint.get("buildNumber") == configured_build:
                value = hint.get("buildId", hint.get("id"))
                if identifier(value):
                    candidates.add(value)
    if len(candidates) > 1:
        raise MetadataUnavailable()
    if not candidates:
        offset = 0
        for _ in range(MAX_BUILD_INVENTORY_PAGES):
            page = get(
                "/actors/" + APIFY_ACTOR + "/builds",
                params={"limit": 1000, "offset": offset, "desc": "true"},
            )
            items = page.get("items")
            if (
                not isinstance(items, list)
                or type(page.get("offset")) is not int
                or page["offset"] != offset
                or type(page.get("count")) is not int
                or page["count"] != len(items)
                or type(page.get("total")) is not int
                or page["total"] < offset + len(items)
            ):
                raise MetadataUnavailable()
            for item in items:
                if (
                    isinstance(item, dict)
                    and item.get("buildNumber") == configured_build
                ):
                    if not identifier(item.get("id")) or item.get(
                        "actId", APIFY_ACTOR_ID
                    ) not in {APIFY_ACTOR_ID, APIFY_ACTOR}:
                        raise MetadataUnavailable()
                    candidates.add(item["id"])
            if candidates:
                break
            if not items or offset + len(items) >= page["total"]:
                break
            offset += len(items)
    if len(candidates) != 1:
        raise MetadataUnavailable()
    immutable_id = candidates.pop()
    try:
        build = get("/actor-builds/" + immutable_id)
    except MetadataUnavailable as exc:
        if exc.status == 404:
            raise PinnedBuildGone(default_number, immutable_id) from None
        raise
    if (
        build.get("id") != immutable_id
        or build.get("actId") not in {APIFY_ACTOR_ID, APIFY_ACTOR}
        or build.get("buildNumber") != configured_build
    ):
        raise MetadataUnavailable()
    # Apify stopped returning imageDigest on 2026-11-27; the immutable build ID, actor, number, schema and pricing
    # still identify the build. A digest that is returned must still be well formed.
    image = build.get("imageDigest")
    if image is not None and (not isinstance(image, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", image)):
        raise MetadataUnavailable()
    return build, default_number


def _build_contract(client, headers, build):
    """The input contract for one exact build: schema shape, its digest, and Apify's own input validation."""
    observed = build["buildNumber"]
    definition = build.get("actorDefinition")
    schema = definition.get("input") if isinstance(definition, dict) else None
    if not isinstance(schema, dict):
        schema = build.get("inputSchema")
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except ValueError:
            schema = {}
    schema = schema if isinstance(schema, dict) else {}
    props = schema.get("properties") or {}
    required = schema.get("required") or []
    username = props.get("username") if isinstance(props, dict) else None
    contract_ok = (
        isinstance(required, list) and "username" in required
        and isinstance(username, dict) and username.get("type") == "array"
    )
    schema_sha = hashlib.sha256(
        json.dumps(schema, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    # Validation supports build numbers/tags; use the exact number whose
    # immutable ID, actor, image and schema were independently resolved above.
    validation = {
        "build": observed,
        "legacy_plural_status": None,
        "correct_singular_status": None,
    }
    common = {
        "resultsLimit": 1,
        "dataDetailLevel": "basicData",
        "includeMusicData": False,
        "onlyPostsNewerThan": "14 days",
    }
    for field, label in [
        ("usernames", "legacy_plural_status"),
        ("username", "correct_singular_status"),
    ]:
        try:
            response = client.post(
                APIFY_BASE + "/actors/" + APIFY_ACTOR + "/validate-input",
                headers=headers,
                params={"build": observed},
                json=dict(common, **{field: ["natgeo"]}),
            )
        except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
            # The same line request_json() draws: no answer is an outage, anything else is not.
            validation[label] = NO_ANSWER
            continue
        except Exception:
            validation[label] = None
            continue
        validation[label] = response.status_code
        if field == "username" and response.status_code == 200:
            try:
                valid = json.loads(response.text).get("valid") is True
            except Exception:
                valid = False  # Apify answered, so an unreadable body is a failed validation, not an outage
            validation["correct_input_valid"] = valid
    validation_ok = (
        validation["legacy_plural_status"] == 400
        and validation.get("correct_input_valid") is True
    )
    return contract_ok, validation_ok, validation, schema_sha, required


TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
NO_ANSWER = "no answer"  # recorded for a validate-input call that got no HTTP answer at all


def _answered(contract):
    """Raise MetadataUnavailable unless Apify itself answered both validate-input checks (200 or 400).

    No answer, or a 429/5xx/401/403, is not Apify judging the build's input.
    """
    validation = contract[2]
    for status in (validation.get("legacy_plural_status"), validation.get("correct_singular_status")):
        if status == NO_ANSWER:
            raise MetadataUnavailable(transport=True)
        if status is None:
            raise MetadataUnavailable()  # the call failed for a reason other than a lost answer
        if status not in (200, 400):
            raise MetadataUnavailable(status)
    return contract


def _newest_apify_build(get, client, headers, actor, pinned_build, pinned_contract):
    """Apify's newest build of the pinned actor, with the same contract checks as the pin.

    Raises MetadataUnavailable on a transport error or a status in TRANSIENT_STATUSES, so an outage stays
    retryable. Any other failed lookup is reported as unavailable instead of raising.

    The newest build is only reported here. Spend maintenance decides whether a run may use it.
    """
    try:
        tagged = actor.get("taggedBuilds")
        latest = tagged.get("latest") if isinstance(tagged, dict) else None
        build_id = latest.get("buildId") if isinstance(latest, dict) else None
        if not isinstance(build_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", build_id):
            return {"unavailable": True}
        if build_id == pinned_build.get("id"):
            build, (contract_ok, validation_ok, validation, schema_sha, _) = pinned_build, pinned_contract
        else:
            build = get("/actor-builds/" + build_id)
            number = build.get("buildNumber")
            if (build.get("id") != build_id or build.get("actId") not in {APIFY_ACTOR_ID, APIFY_ACTOR}
                    or not isinstance(number, str) or not re.fullmatch(r"\d+\.\d+\.\d+", number)):
                return {"unavailable": True}
            contract_ok, validation_ok, validation, schema_sha, _ = _answered(_build_contract(client, headers, build))
    except MetadataUnavailable as exc:
        if exc.transport or exc.status in TRANSIENT_STATUSES:
            raise  # an outage is not a missing or changed build, so the night retries instead of guessing
        return {"unavailable": True}
    except Exception:
        return {"unavailable": True}
    return {
        "number": build.get("buildNumber"),
        "id": build.get("id"),
        "status": build.get("status"),
        "contract_ok": bool(contract_ok),
        "validation_ok": bool(validation_ok),
        "input_schema_sha256": schema_sha,
    }


def _fallback_apify_build(get, client, headers, actor, pinned_number, pinned_id):
    """The actor's tagged latest build when the pinned build is gone, held to the same checks as the pin.

    It must be a SUCCEEDED build of this actor whose input contract and Apify's own input validation both pass.
    No such build raises ApifyBuildMissing. An outage while checking it raises MetadataUnavailable: an outage is not
    a missing build. Only the expected failures are mapped; a programming error propagates.
    """
    tagged = actor.get("taggedBuilds")
    latest = tagged.get("latest") if isinstance(tagged, dict) else None
    build_id = latest.get("buildId") if isinstance(latest, dict) else None
    if not isinstance(build_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", build_id):
        raise ApifyBuildMissing()
    try:
        build = get("/actor-builds/" + build_id)
    except MetadataUnavailable as exc:
        if exc.status == 404:
            raise ApifyBuildMissing() from None
        raise  # an outage or a refusal says nothing about whether the build exists
    number = build.get("buildNumber")
    if (build.get("id") != build_id or build.get("actId") not in {APIFY_ACTOR_ID, APIFY_ACTOR}
            or not isinstance(number, str) or not re.fullmatch(r"\d+\.\d+\.\d+", number)
            or build.get("status") != "SUCCEEDED"):
        raise ApifyBuildMissing()
    if build_id == pinned_id or number == pinned_number:
        raise MetadataUnavailable()  # the pin answered 404 yet the latest tag names it: the reads disagree
    image = build.get("imageDigest")
    if image is not None and (not isinstance(image, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", image)):
        raise ApifyBuildMissing()
    contract = _answered(_build_contract(client, headers, build))
    contract_ok, validation_ok, _, _, _ = contract
    if not contract_ok or not validation_ok:
        raise ApifyBuildMissing()
    return build, contract


def inspect_apify(client, token, configured_build, now, *, configured_build_id=None):
    """Read-only Apify metadata: the anchor build (the last good build, or a policy pin) and the tagged latest build.

    Without an anchor only the latest build is inspected. A night may run when either the anchor or the latest
    build passes the input contract; when neither does the build is missing. An outage at either is unavailable.
    """
    anchored = configured_build not in (None, "")
    if anchored and (not isinstance(configured_build, str) or not re.fullmatch(
        r"\d+\.\d+\.\d+", configured_build
    )):
        raise MetadataUnavailable()
    headers = {"Authorization": "Bearer " + token}

    def get(path, *, params=None):
        body = request_json(
            client, "GET", APIFY_BASE + path, headers=headers, params=params
        )
        data = body.get("data")
        if not isinstance(data, dict):
            raise MetadataUnavailable()
        return data

    user = get("/users/me")
    usage = get("/users/me/usage/monthly")
    limits = get("/users/me/limits")
    actor = get("/actors/" + APIFY_ACTOR)
    pin_gone = False
    try:
        if not anchored:
            if actor.get("id") != APIFY_ACTOR_ID:
                raise MetadataUnavailable()
            build, pinned_contract = _fallback_apify_build(get, client, headers, actor, None, None)
            observed_default = None
        else:
            build, observed_default = _exact_apify_build(
                get, actor, configured_build, configured_build_id
            )
            pinned_contract = _answered(_build_contract(client, headers, build))
    except PinnedBuildGone as gone:
        # Apify deleted the pinned build. The actor's latest build may stand in for it, but only after passing the
        # checks the pin passes; spend maintenance decides whether the policy allows using it.
        build, pinned_contract = _fallback_apify_build(
            get, client, headers, actor, configured_build, gone.pinned_id
        )
        observed_default = gone.observed_default
        pin_gone = True
    observed = build["buildNumber"]
    contract_ok, validation_ok, validation, schema_sha, required = pinned_contract
    newest_build = _newest_apify_build(get, client, headers, actor, build, pinned_contract)
    active_prices = [
        p
        for p in actor.get("pricingInfos", [])
        if isinstance(p, dict)
        and iso_time(p.get("startedAt"))
        and iso_time(p["startedAt"]) <= now
    ]
    pricing = (
        max(active_prices, key=lambda p: iso_time(p["startedAt"]))
        if active_prices
        else {}
    )
    events = (pricing.get("pricingPerEvent") or {}).get("actorChargeEvents") or {}
    event_prices = {
        str(event): {
            str(tier): decimal_amount((entry or {}).get("tieredEventPriceUsd"))
            for tier, entry in (detail.get("eventTieredPricingUsd") or {}).items()
        }
        for event, detail in events.items()
        if isinstance(detail, dict)
    }
    billing = inspect_apify_billing(user, usage, limits, now)
    pin_ok = anchored and configured_build == observed and build.get("status") == "SUCCEEDED"
    anchor_contract_ok = bool(pin_ok and contract_ok and validation_ok)
    newest_ok = bool(
        isinstance(newest_build, dict) and not newest_build.get("unavailable")
        and newest_build.get("status") == "SUCCEEDED"
        and newest_build.get("contract_ok") and newest_build.get("validation_ok")
    )
    if not (anchor_contract_ok or ((pin_gone or not anchored) and contract_ok and validation_ok) or newest_ok):
        raise ApifyBuildMissing()  # neither the anchor nor the latest build can run tonight
    ready = bool(billing["status"] != "unknown" and event_prices)
    account_id = str(user.get("id") or "")
    return {
        "status": "metadata_verified" if ready else "incomplete",
        "credential_fingerprint": hashlib.sha256(token.encode()).hexdigest()[:16],
        "account_fingerprint": (
            hashlib.sha256(account_id.encode()).hexdigest()[:16] if account_id else None
        ),
        "billing": billing,
        "observed_default_build": observed_default,
        "configured_build": configured_build if anchored else None,
        "actor_id": APIFY_ACTOR_ID,
        "input_schema_sha256": schema_sha,
        "build_pin_verified": bool(pin_ok),
        "build_contract_ok": anchor_contract_ok,
        **({"pinned_build_missing": True} if pin_gone else {}),
        "build_id": build.get("id"),
        "image_digest": build.get("imageDigest"),
        "newest_build": newest_build,
        "required_input_fields": required,
        "username_contract_verified": contract_ok,
        "input_validation": validation,
        "pricing": {
            "started_at": pricing.get("startedAt"),
            "model": pricing.get("pricingModel"),
            "minimum_run_charge_cap_usd": decimal_amount(
                pricing.get("minimalMaxTotalChargeUsd")
            ),
            "event_prices_usd": event_prices,
        },
        "actor_started": False,
    }


def credential_identity(key):
    """Expose a stable correlation hash and a masked suffix, never a whole key."""
    return {
        "credential_fingerprint": hashlib.sha256(key.encode()).hexdigest()[:16],
        "masked_last4": "..." + key[-4:] if len(key) > 8 else "[redacted]",
    }


def inspect_gemini(client, key, required_models):
    found = {}
    token = None
    seen_tokens = set()
    for _ in range(20):
        body = request_json(
            client,
            "GET",
            MODEL_BASE,
            headers={"x-goog-api-key": key},
            params={"pageToken": token} if token else {},
        )
        for model in body.get("models", []):
            name = str(model.get("name", "")).removeprefix("models/")
            if name in required_models:
                found[name] = model.get("supportedGenerationMethods") or []
        token = body.get("nextPageToken")
        if not token:
            break
        if token in seen_tokens:
            raise MetadataUnavailable()
        seen_tokens.add(token)
    else:
        raise MetadataUnavailable()
    missing = sorted(set(required_models) - set(found))
    return {
        "status": "metadata_verified" if not missing else "incomplete",
        "required_models": list(required_models),
        "available_required_models": found,
        "missing_models": missing,
        **credential_identity(key),
        "billing_status": "unknown",
        "free_tier_verified": False,
        "inference_performed": False,
    }


def inspect_unsplash(client, key):
    try:
        response = client.get(
            "https://api.unsplash.com/photos",
            headers={"Authorization": "Client-ID " + key},
            params={"per_page": 1},
        )
        if response.status_code != 200 or not isinstance(
            json.loads(response.text), list
        ):
            raise MetadataUnavailable(response.status_code)
        limit = response.headers.get("X-Ratelimit-Limit")
        remaining = response.headers.get("X-Ratelimit-Remaining")
        return {
            "status": "metadata_verified",
            "rate_limit": int(limit) if limit and limit.isdigit() else None,
            "rate_limit_remaining": (
                int(remaining) if remaining and remaining.isdigit() else None
            ),
            "image_downloaded": False,
            "download_tracking_triggered": False,
        }
    except MetadataUnavailable:
        raise
    except Exception:
        raise MetadataUnavailable() from None


def inspect_bfl(client, key):
    """Official read-only credits endpoint; balance is not a verified free grant."""
    body = request_json(
        client, "GET", "https://api.bfl.ai/v1/credits", headers={"x-key": key}
    )
    raw = body.get("credits")
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        raise MetadataUnavailable()
    credits = decimal_amount(raw)
    if credits is None:
        raise MetadataUnavailable()
    return {
        "status": "metadata_verified",
        "balance_credits": credits,
        "credential_fingerprint": hashlib.sha256(key.encode()).hexdigest()[:16],
        "billing_status": "unknown",
        "cash_allowance_verified": False,
        "auto_topup_status": "unknown",
        "credit_expiry_status": "unknown",
        "tariff_status": "unknown",
        "generation_performed": False,
        "request_made": True,
    }


def run_preflight(client, env: Mapping[str, str], *, now=None, required_models=None):
    now = now or datetime.now(timezone.utc)
    required_models = list(
        required_models or ["gemini-3.8-flash", "gemini-embedding-001"]
    )
    report = {
        "schema_version": 1,
        "observed_at": now.isoformat(),
        "mode": "metadata_only",
        "release_decision": "NO_GO",
        "metadata_ok": False,
        "remaining_launch_gates": [
            "Live ingestion and rendered output not exercised",
            "Gemini billing/free-tier eligibility unknown",
            "BFL pricing and account allowance unknown",
            "Shared spend ledger not provisioned or reconciled",
        ],
    }
    keys = {
        "apify": env.get("APIFY_TOKEN") or env.get("APIFY_API_TOKEN"),
        "gemini": env.get("GEMINI_API_KEY"),
        "unsplash": env.get("UNSPLASH_ACCESS_KEY"),
        "bfl": env.get("BFL_API_KEY"),
    }
    for name, key in keys.items():
        if not key:
            report[name] = {"status": "missing_credentials"}
            continue
        try:
            if name == "apify":
                result = inspect_apify(
                    client,
                    key,
                    env.get("APIFY_INSTAGRAM_BUILD"),
                    now,
                    configured_build_id=env.get("APIFY_INSTAGRAM_BUILD_ID"),
                )
            elif name == "gemini":
                result = inspect_gemini(client, key, required_models)
            elif name == "unsplash":
                result = inspect_unsplash(client, key)
            else:
                result = inspect_bfl(client, key)
            report[name] = result
        except ApifyBuildMissing:
            report[name] = {
                "status": "apify_build_missing",
                "http_status": 404,
                "error": "Apify has no usable scraper build; raw error omitted",
            }
        except MetadataUnavailable as exc:
            report[name] = {
                "status": "unavailable",
                "http_status": exc.status,
                **({"transport_error": True} if exc.transport else {}),
                "error": "Provider metadata request failed; raw error omitted",
            }
        except Exception:
            report[name] = {
                "status": "unavailable",
                "http_status": None,
                "error": "Provider metadata invalid or unavailable; raw error omitted",
            }
    if keys.get("gemini"):
        report["gemini"].update(credential_identity(keys["gemini"]))
    if keys.get("bfl") and report["bfl"]["status"] == "unavailable":
        report["bfl"]["credential_fingerprint"] = credential_identity(keys["bfl"])["credential_fingerprint"]
    report["metadata_ok"] = all(
        report[name]["status"] == "metadata_verified" for name in keys
    )
    return safe_json(report, list(keys.values()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--required-model", action="append", dest="required_models")
    args = parser.parse_args(argv)
    # Disable redirects so credentials cannot follow a provider redirect.
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        report = run_preflight(client, os.environ, required_models=args.required_models)
    encoded = json.dumps(report, indent=2) + "\n"
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0 if report["metadata_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
