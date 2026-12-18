"""Apify entry point: read the input, read the websites, save one row per website."""
from __future__ import annotations

import asyncio
import re

from apify import Actor, Event

from . import __version__
from .crawl import Options, crawl_many

EVENT = "website-with-contacts"          # the pay-per-event name; its price is set in Apify Console
STATE_KEY = "STATE"


def site_key(text: str) -> str:
    """Two spellings of one website share a key: the scheme, a leading "www." and a trailing slash are ignored."""
    return re.sub(r"^(https?://)?(www\.)?", "", str(text).strip().lower()).rstrip("/")


def _is_address(text: str) -> bool:
    return "://" in text or "." in text.split("/")[0].strip(".")


def _addresses_in(line: str) -> list[str]:
    """The web addresses written in one line of input. Other words around them ("Acme Inc acme.com") are dropped."""
    found = []
    for word in line.split():
        word = word.strip("\"'()<>")
        parts = [part for part in re.split(r"[,;]", word) if part]
        # "a.com,b.org" is two websites; "shop.pl/list,id,12" is one address that has commas in it.
        pieces = parts if len(parts) > 1 and all(_is_address(part) for part in parts) else [word.rstrip(".,;")]
        found += [piece for piece in pieces if _is_address(piece)]
    return found


def clean_inputs(raw) -> tuple[list[str], int]:
    """One entry per website, in the order given. Returns the list and how many repeats were dropped."""
    seen, out, repeats = set(), [], 0
    for item in ([raw] if isinstance(raw, str) else raw or []):
        if isinstance(item, dict):
            item = item.get("url") or item.get("website") or ""
        for line in re.split(r"[\r\n]+", str(item or "")):
            line = line.strip().strip("\"'")
            if not line:
                continue
            # A line with no address in it stays whole, so it comes back as one "not a web address" row.
            for text in _addresses_in(line) or [line]:
                key = site_key(text)
                if key in seen:
                    repeats += 1
                    continue
                seen.add(key)
                out.append(text)
    return out, repeats


def _number(value, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(value)))
    except (TypeError, ValueError):
        return default


async def saved_rows() -> dict[str, dict]:
    """The rows this run has already saved, by the input they belong to. Empty for a run that is just starting."""
    dataset = await Actor.open_dataset()
    rows = {}
    async for item in dataset.iterate_items(fields=["input", "status", "emails", "phones"]):
        if item.get("input"):
            rows[item["input"]] = {"status": item.get("status"),
                                   "withContacts": bool(item.get("emails") or item.get("phones"))}
    return rows


async def main() -> None:
    async with Actor:
        actor_input = await Actor.get_input() or {}
        websites, repeats = clean_inputs(actor_input.get("websites"))
        if not websites:
            await Actor.fail(status_message="No websites given. Add at least one address to the Websites field.")
            return
        country = str(actor_input.get("defaultCountry") or "").strip().upper()
        if country and not re.fullmatch(r"[A-Z]{2}", country):
            Actor.log.warning("Default country %r is not a two-letter code and is ignored.", country)
            country = ""
        opts = Options(
            max_pages=_number(actor_input.get("maxPagesPerWebsite"), 6, 1, 15),
            default_country=country or None,
            generic_only=bool(actor_input.get("genericEmailsOnly", False)),
            check_email_domain=bool(actor_input.get("checkEmailDomain", True)),
            respect_robots=bool(actor_input.get("respectRobotsTxt", True)),
        )
        concurrency = _number(actor_input.get("maxConcurrency"), 20, 1, 50)

        # A run can be stopped and carried on later, or moved to another server part-way. The rows that are already
        # saved are the record of what is done, so nothing is read or charged twice. The state record covers rows
        # saved a moment before a planned move, which the list of rows may not show yet.
        state = await Actor.get_value(STATE_KEY) or {}
        finished = set(state.get("finished") or [])
        counts = {"read": 0, "withContacts": 0, "blocked": 0, "unreachable": 0, **(state.get("counts") or {})}
        saved = await saved_rows()
        if saved:
            finished |= set(saved)
            counts = {"read": len(saved), "withContacts": sum(row["withContacts"] for row in saved.values()),
                      "blocked": sum(row["status"] == "blocked" for row in saved.values()),
                      "unreachable": sum(row["status"] == "unreachable" for row in saved.values())}
        todo = [site for site in websites if site not in finished]
        Actor.log.info("Company Website Contact Finder %s: %d websites (%d repeats dropped, %d already done).",
                       __version__, len(websites), repeats, len(websites) - len(todo))

        async def save_state(_event=None) -> None:
            await Actor.set_value(STATE_KEY, {"finished": sorted(finished), "counts": counts})

        stop, moving = asyncio.Event(), False

        async def on_migrating(_event=None) -> None:
            nonlocal moving
            moving = True
            stop.set()                        # take no new websites; the ones in progress finish and are saved
            await save_state()

        async def on_aborting(_event=None) -> None:
            stop.set()                        # the run is being stopped: take no new websites
            await save_state()                # a resumed run then skips what is already saved and charged

        Actor.on(Event.PERSIST_STATE, save_state)     # fires about once a minute
        Actor.on(Event.MIGRATING, on_migrating)
        Actor.on(Event.ABORTING, on_aborting)
        charging = Actor.get_charging_manager()
        paid_row = asyncio.Lock()             # one paid row at a time, so the limit check and the save stay together
        stopped_by_budget = False

        async def on_result(record: dict) -> bool:
            nonlocal stopped_by_budget
            keep_going = True
            if record["emails"] or record["phones"]:
                async with paid_row:
                    if charging.is_event_charge_limit_reached(EVENT):
                        stopped_by_budget = True
                        return False              # past the user's spending limit: not saved, not charged
                    result = await Actor.push_data(record, charged_event_name=EVENT)
                if result.event_charge_limit_reached:
                    stopped_by_budget, keep_going = True, False       # that was the last one the limit allows
                counts["withContacts"] += 1
            else:
                await Actor.push_data(record)     # nothing found: saved for the record, free
            finished.add(record["input"])
            counts["read"] += 1
            if record["status"] in ("blocked", "unreachable"):
                counts[record["status"]] += 1
            if counts["read"] % 25 == 0:
                await Actor.set_status_message(
                    f"{counts['read']} of {len(websites)} websites read, {counts['withContacts']} with contact details")
            return keep_going

        try:
            if todo and not charging.is_event_charge_limit_reached(EVENT):
                await crawl_many(todo, opts, concurrency, on_result, collect=False, stop=stop)
            elif todo:
                stopped_by_budget = True
        finally:
            await save_state()
        if moving and not stopped_by_budget and len(finished) < len(websites):
            Actor.log.info("The run is being moved to another server. It carries on there with the websites that are left.")
            await Actor.reboot()
            return
        left = len(websites) - len(finished)
        summary = {**counts, "websites": len(websites), "notRead": left, "repeatsDropped": repeats, "version": __version__}
        await Actor.set_value("SUMMARY", summary)
        message = f"{counts['read']} {'website' if counts['read'] == 1 else 'websites'} read, {counts['withContacts']} with contact details."
        if stopped_by_budget and left:
            missing = "1 website is" if left == 1 else f"{left} websites are"
            message += f" Stopped at your spending limit for this run; {missing} not in the results."
        Actor.log.info(message)
        await Actor.set_status_message(message, is_terminal=True)
