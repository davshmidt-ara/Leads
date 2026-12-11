"""Test runs: try several client channels for one business and compare them on real data.

businesses/<slug>/channels.json lists the channels to try:

  {"channels": [
     {"name": "hosts_direct", "hypothesis": "Independent hosts sign up one by one",
      "around": [43.508, 16.44, 12000], "categories": ["holiday_rental_home"],
      "leverage": 1, "per_category": 300},
     {"name": "investors_linkedin", "kind": "manual", "hypothesis": "...", "how": "Apollo / LinkedIn search"}
  ]}

Each "overture" channel (the default kind) is collected into the business's lead list with the channel
name as the lead source, then scored with the business's own rules. The comparison ranks channels by
reachable, strongly fitting accounts: hot leads with an email or phone, times "leverage" (how many end
customers one deal brings - e.g. a property manager with many flats; an assumption until outreach proves it). "manual" channels cannot be
measured from open data here; they are listed with how to test them by hand.
"""
import json
import os
import time

from . import config, outreach, scoring
from .db import Store, domain, keys
from .sources import overture

COLUMNS = ["channel", "found", "new", "email", "phone", "contactable", "fit", "hot", "chains", "leverage", "value"]


def load(slug):
    path = os.path.join(config.business_dir(slug), "channels.json")
    if not os.path.exists(path):
        raise config.ConfigError(f"{path} not found - list the channels to test there (see leadgen/testrun.py)")
    with open(path, encoding="utf-8") as f:
        try:
            spec = json.load(f)
        except json.JSONDecodeError as ex:
            raise config.ConfigError(f"{path}: {ex}")
    chans = spec.get("channels") or []
    names = [c.get("name") for c in chans]
    if not chans or not all(names) or len(set(names)) != len(names):
        raise config.ConfigError(f"{path}: each channel needs a unique name")
    return chans


def _measure(leads, cfg):
    w = cfg["scoring"]
    n = len(leads)
    email = sum(bool(l["email"]) for l in leads)
    phone = sum(bool(l["phone"]) for l in leads)
    contact = [l for l in leads if l["email"] or l["phone"]]
    fit = [l for l in contact if l["score"] >= w["warm"]]
    own = sum(1 for l in leads if l["email"] and domain(l["website"]) and l["email"].split("@")[-1].endswith(domain(l["website"])))
    return {"found": n, "email": email, "phone": phone, "contactable": len(contact), "fit": len(fit),
            "hot": sum(1 for l in fit if l["score"] >= w["hot"]), "own_email": own,
            "chains": sum("chain:" in (l["notes"] or "") for l in leads),
            "avg_score": round(sum(l["score"] for l in leads) / n) if n else 0}


def run(slug, only=None, log=print):
    cfg = config.load(slug)
    chans = load(slug)
    base = dict(cfg["sources"].get("overture") or {})
    store = Store(config.db_path(slug))
    results = []
    try:
        for ch in chans:
            if only and ch["name"] not in only:
                continue
            res = {"channel": ch["name"], "kind": ch.get("kind", "overture"), "hypothesis": ch.get("hypothesis", ""),
                   "leverage": ch.get("leverage", 1), "how": ch.get("how", ""), "error": None}
            results.append(res)
            if res["kind"] == "manual":
                log(f"[{ch['name']}] manual channel - not measurable from open data, listed in the report")
                continue
            sc = {**base, **{k: v for k, v in ch.items() if k in (
                "around", "bbox", "categories", "min_confidence", "per_category", "limit", "skip_chains",
                "chain_size", "big_chain")}}
            sc.setdefault("limit", 2000)
            t = time.time()
            found = new = 0
            res["ids"] = ids = set()
            try:
                with store.batch():
                    for lead in overture.collect(cfg, sc, log=lambda m, c=ch["name"]: log(f"[{c}] {m}")):
                        found += 1
                        new += store.add(ch["name"], lead)
                        row = store._find(keys({k: v for k, v in lead.items() if v}))
                        if row:                         # also counts leads another channel found first
                            ids.add(row["id"])
            except (overture.OvertureError, config.ConfigError, OSError, ValueError) as ex:
                res["error"] = str(ex)
                log(f"[{ch['name']}] failed: {ex}")
            res.update(collected=found, new=new, seconds=round(time.time() - t, 1))
            log(f"[{ch['name']}] {found} found, {new} new ({res['seconds']}s)")
        scoring.score_all(store, cfg)
        outreach.draft_all(store, cfg, min_score=cfg["scoring"]["warm"])
        rows = store.all()
    finally:
        store.close()
    for res in results:
        if res["kind"] == "manual" or res["error"]:
            res.pop("ids", None)
            continue
        ids = res.pop("ids", set())
        mine = [l for l in rows if l["id"] in ids]
        res.update(_measure(mine, cfg))
        res["value"] = res["hot"] * res["leverage"]
        res["sample"] = [{"name": l["company"] or l["name"], "score": l["score"], "email": l["email"],
                          "phone": l["phone"], "location": l["location"]}
                         for l in sorted(mine, key=lambda l: -l["score"])[:5]]
    measured = sorted((r for r in results if r["kind"] != "manual" and not r["error"]), key=lambda r: -r["value"])
    return {"slug": slug, "name": cfg["name"], "ran_at": time.strftime("%Y-%m-%d"), "channels": results,
            "ranking": [r["channel"] for r in measured]}


def _pct(a, b):
    return f"{round(100 * a / b)}%" if b else "-"


def table(out):
    lines = ["| Channel | Found | With email | With phone | Contactable | Good fit | Hot | Chains | Leverage | Value |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name in out["ranking"]:
        r = next(c for c in out["channels"] if c["channel"] == name)
        lines.append(f"| {name} | {r['found']} | {r['email']} ({_pct(r['email'], r['found'])}) | "
                     f"{r['phone']} ({_pct(r['phone'], r['found'])}) | {r['contactable']} | {r['fit']} | {r['hot']} | "
                     f"{r['chains']} | x{r['leverage']} | {r['value']} |")
    return "\n".join(lines)


def report(out):
    """Markdown summary of a run (the measured part; the business's TEST_RUN.md adds the judgement)."""
    md = [f"# Test run: {out['name']} ({out['ran_at']})", "",
          "Value = hot leads that can be contacted (email or phone) x leverage (end customers one deal "
          "brings - an assumption until outreach proves it). Open data measures reach and fit, not "
          "willingness to buy: confirm the top channels with a small outreach test.", "", table(out), ""]
    for r in out["channels"]:
        md.append(f"## {r['channel']}" + (" (manual)" if r["kind"] == "manual" else ""))
        if r["hypothesis"]:
            md.append(f"Hypothesis: {r['hypothesis']}")
        if r["kind"] == "manual":
            md.append(f"How to test: {r['how']}")
        elif r["error"]:
            md.append(f"Failed: {r['error']}")
        else:
            md.append(f"{r['found']} found ({r['new']} new to the list), {r['contactable']} contactable, "
                      f"{r['fit']} good fit, average score {r['avg_score']}, {r['own_email']} emails on the business's own domain.")
            for s in r["sample"]:
                md.append(f"- {s['name']} ({s['score']}) {s['email'] or s['phone'] or ''} - {s['location'] or ''}")
        md.append("")
    return "\n".join(md)
