#!/usr/bin/env python3
"""
SpendOptix Inventory QA, Live Verifier & Planner Search Prototype
Zero-dependency Python 3 CLI (uses standard library only; Python 3.9+).

Usage:
    python spendoptix_audit.py audit-raw
    python spendoptix_audit.py verify-live
    python spendoptix_audit.py search
    python spendoptix_audit.py all
"""

import csv
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

PARENT_FAMILY_HINTS = {
    "bhaskar": "DB Corp Ltd.",
    "dainikbhaskar": "DB Corp Ltd.",
    "ndtv": "NDTV",
    "jiohotstar": "JioStar",
    "way2news": "Way2Online",
}


def load_csv(filename: str) -> list[dict[str, str]]:
    """Read a UTF-8 CSV file into a list of row dicts."""
    with (BASE_DIR / filename).open("r", encoding="utf-8", newline="") as f:
        return [{k.strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]


def print_table(headers: list[str], rows: list[list[object]]) -> None:
    """Print a clean ASCII table using standard library only."""
    if not rows:
        print("(no rows)")
        return
    str_rows = [[str(cell) for cell in row] for row in rows]
    widths = [max(len(headers[i]), *(len(r[i]) for r in str_rows)) for i in range(len(headers))]
    sep = "+-" + "-+-".join("-" * w for w in widths) + "-+"
    fmt = "| " + " | ".join(f"{{:<{w}}}" for w in widths) + " |"
    print(sep)
    print(fmt.format(*headers))
    print(sep)
    for row in str_rows:
        print(fmt.format(*row))
    print(sep)


def normalize_entity_key(name: str) -> str:
    """Normalize site/app name to detect near-duplicates across platforms."""
    cleaned = re.sub(r"\.(com|in|co\.in|org)$", "", name.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*-\s*short news app", "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]", "", cleaned.lower())


def audit_raw_data() -> None:
    """Lint raw_sample_inventory.csv and the tv9hindi.com audience split."""
    raw_rows = load_csv("raw_sample_inventory.csv")
    findings: list[list[str]] = []
    entity_map: dict[str, list[dict[str, str]]] = {}
    valid_envs = {"App", "Web/mWeb", "CTV"}

    for r in raw_rows:
        row_label = f"Row {r['row']} ({r['site_or_app']})"

        if r["environment"] not in valid_envs:
            findings.append(["MEDIUM", row_label, f"Non-normalized environment \"{r['environment']}\""])

        if "+" in r["language"] or r["language"].lower() == "multilingual":
            findings.append(["HIGH", row_label, f"Unparseable language token \"{r['language']}\""])

        if r["platform"] == "Mobile OTT" and "short news" in r["site_or_app"].lower():
            findings.append(["HIGH", row_label, "Short-news app misclassified as Mobile OTT / Video"])

        key = normalize_entity_key(r["site_or_app"])
        entity_map.setdefault(key, []).append(r)

    # Detect duplicate / multi-row entities
    for key, group in entity_map.items():
        if len(group) > 1:
            rows_list = ", ".join(f"#{g['row']} ({g['platform']}/{g['media_type']})" for g in group)
            same_media = len({g["media_type"] for g in group}) == 1 or key == "way2news"
            findings.append([
                "HIGH" if same_media else "INFO",
                f"Entity \"{key}\"",
                f"Appears across multiple rows [{rows_list}] - needs parent_publisher link & dedupe check",
            ])

    # Detect unlinked parent-family siblings (e.g., bhaskar.com + Dainik Bhaskar)
    family_groups: dict[str, list[str]] = {}
    for r in raw_rows:
        fam = PARENT_FAMILY_HINTS.get(normalize_entity_key(r["site_or_app"]))
        if fam:
            family_groups.setdefault(fam, []).append(f"#{r['row']} {r['site_or_app']}")

    for fam, members in family_groups.items():
        if len(members) > 1:
            findings.append([
                "MEDIUM",
                f"Parent \"{fam}\"",
                f"Unlinked sibling rows without parent_publisher ID: {' + '.join(members)}",
            ])

    # Audit tv9hindi.com audience split
    tv9_split = {
        "gender": {"Male": 62, "Female": 38},
        "age": {"18-24": 18, "25-34": 26, "35-44": 24, "45-54": 14, "55+": 18},
        "hhi": {"Premium": 4, "UpperMiddle": 12, "Middle": 27, "LowerMiddle": 33, "Value": 25},
    }
    for dim, buckets in tv9_split.items():
        total = sum(buckets.values())
        if total != 100:
            findings.append(["HIGH", "tv9hindi.com split", f"Dimension \"{dim}\" sums to {total}% (expected 100%)"])

    if tv9_split["age"]["55+"] > tv9_split["age"]["45-54"]:
        findings.append([
            "MEDIUM",
            "tv9hindi.com split",
            f"Age anomaly: 55+ ({tv9_split['age']['55+']}%) > 45-54 ({tv9_split['age']['45-54']}%) on Indian Hindi news web",
        ])

    print("=== RAW INVENTORY & AUDIENCE SPLIT QA REPORT ===")
    print_table(["severity", "row", "issue"], findings)


def fetch_text(url: str, timeout: int = 8) -> tuple[int, str]:
    """Fetch URL and return (http_status, decoded_body)."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def verify_live_domains() -> None:
    """Crawl live ads.txt / app-ads.txt and HTML <html lang> tags for sample rows."""
    targets = [
        {"row": 1, "name": "JioHotstar", "ads_url": "https://www.hotstar.com/app-ads.txt", "html_url": None, "claimed": "Hindi, English"},
        {"row": 3, "name": "facebook.com", "ads_url": "https://www.facebook.com/ads.txt", "html_url": None, "claimed": "English"},
        {"row": 4, "name": "whatsapp.com", "ads_url": "https://www.whatsapp.com/ads.txt", "html_url": None, "claimed": "English"},
        {"row": 5, "name": "Netflix", "ads_url": "https://www.netflix.com/ads.txt", "html_url": None, "claimed": "Hindi, English"},
        {"row": 6, "name": "bhaskar.com", "ads_url": "https://www.bhaskar.com/ads.txt", "html_url": "https://www.bhaskar.com/", "claimed": "Marathi"},
        {"row": 10, "name": "ndtv.in", "ads_url": "https://www.ndtv.in/ads.txt", "html_url": "https://www.ndtv.in/", "claimed": "English"},
        {"row": 13, "name": "Way2News", "ads_url": "https://www.way2news.com/app-ads.txt", "html_url": "https://www.way2news.com/", "claimed": "Telugu, Tamil, + Hindi"},
        {"row": 15, "name": "Roblox", "ads_url": "https://www.roblox.com/app-ads.txt", "html_url": None, "claimed": "English"},
        {"row": 16, "name": "sarkariresult.com", "ads_url": "https://sarkariresult.com/ads.txt", "html_url": "https://sarkariresult.com/", "claimed": "Hindi"},
    ]

    results: list[list[object]] = []
    for t in targets:
        status: object = "ERR"
        valid_lines = 0
        direct = 0
        reseller = 0
        html_lang = "N/A"
        verdict = "OK"

        try:
            status, txt = fetch_text(t["ads_url"])
            parsed_rels: list[str] = []
            for raw_line in txt.splitlines():
                line = raw_line.split("#", 1)[0].strip()
                if not line:
                    continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3:
                    rel = parts[2].upper()
                    if rel in {"DIRECT", "RESELLER"}:
                        parsed_rels.append(rel)

            valid_lines = len(parsed_rels)
            direct = sum(1 for r in parsed_rels if r == "DIRECT")
            reseller = sum(1 for r in parsed_rels if r == "RESELLER")

            if int(status) >= 400 or valid_lines == 0:
                verdict = "Not open programmatic in DV360"
            elif valid_lines == 1 and "netflix.com" in txt.lower():
                verdict = "No external SSPs / no India ad tier"
            elif reseller > direct * 4:
                pct = round((reseller / valid_lines) * 100)
                verdict = f"High reseller bloat ({pct}%)"
        except Exception as exc:
            verdict = f"FETCH_ERROR: {exc}"

        if t["html_url"]:
            try:
                _, html = fetch_text(t["html_url"])
                match = re.search(r"<html[^>]*\blang=[\"']?([^\"'\s>]+)", html, flags=re.IGNORECASE)
                html_lang = match.group(1) if match else "missing"
                if html_lang.lower().startswith("hi") and "hindi" not in t["claimed"].lower():
                    verdict = f"Language mismatch (HTML={html_lang} vs '{t['claimed']}')"
            except Exception:
                html_lang = "err"

        results.append([t["row"], t["name"], status, valid_lines, direct, reseller, html_lang, verdict])

    print("=== LIVE ADS.TXT / APP-ADS.TXT & HTML LANGUAGE VERIFICATION ===")
    print_table(["row", "site_or_app", "ads_status", "valid_lines", "direct", "reseller", "html_lang", "verdict"], results)


def run_planner_search() -> None:
    """
    Simulated planner-console query engine for:
    'Hindi news, mobile, Uttar Pradesh, women 25-34, floor under Rs 100'
    """
    cleaned = load_csv("cleaned_inventory.csv")

    # ILLUSTRATIVE MOCK WEIGHTS ONLY (not measured UP/Women 25-34 traffic).
    # Demonstrates the console schema & ranking behavior proposed in the write-up.
    ILLUSTRATIVE_MOCK_ENRICHMENT = {
        "SOX-003": {"up_share": 0.24, "w25_34_share": 0.11, "mock_cpm_inr": 72, "editorial_trust": 0.95},
        "SOX-004": {"up_share": 0.22, "w25_34_share": 0.12, "mock_cpm_inr": 74, "editorial_trust": 0.95},
        "SOX-007": {"up_share": 0.26, "w25_34_share": 0.10, "mock_cpm_inr": 75, "editorial_trust": 0.92},
        "SOX-008": {"up_share": 0.20, "w25_34_share": 0.10, "mock_cpm_inr": 94, "editorial_trust": 0.92},
        "SOX-009": {"up_share": 0.08, "w25_34_share": 0.11, "mock_cpm_inr": 78, "editorial_trust": 0.72},
        "SOX-010": {"up_share": 0.18, "w25_34_share": 0.11, "mock_cpm_inr": 76, "editorial_trust": 0.78},
        "SOX-005": {"up_share": 0.25, "w25_34_share": 0.10, "mock_cpm_inr": 76, "editorial_trust": 0.85},
    }

    eligible: list[dict[str, object]] = []
    excluded: list[list[str]] = []

    for row in cleaned:
        langs = [s.strip().lower() for s in row["languages"].split("|")]
        floor = int(float(row["floor_cpm_inr"]))
        is_buyable = row["buyable_in_dv360"].lower() == "true"
        is_hindi = "hindi" in langs
        is_news = "news" in row["genre"].lower()
        channel = row["device_channel"].lower()
        is_mobile = "mobile" in channel or "mweb" in channel
        is_under_100 = floor <= 100
        is_mfa_risk = "mfa" in row["planner_note"].lower()

        reasons: list[str] = []
        if not is_buyable:
            reasons.append("not buyable in DV360")
        if not is_hindi:
            reasons.append("not Hindi")
        if not is_news:
            reasons.append(f"genre=\"{row['genre']}\"")
        if not is_mobile:
            reasons.append(f"device=\"{row['device_channel']}\"")
        if not is_under_100:
            reasons.append(f"floor Rs {floor} > Rs 100")
        if is_mfa_risk:
            reasons.append("excluded by default (MFA/clutter risk)")

        if reasons:
            excluded.append([row["entity_id"], row["site_or_app"], "; ".join(reasons)])
            continue

        meta = ILLUSTRATIVE_MOCK_ENRICHMENT.get(
            row["entity_id"],
            {"up_share": 0.15, "w25_34_share": 0.10, "mock_cpm_inr": floor + 15, "editorial_trust": 0.80},
        )
        mock_target_reach_m = round(float(row["reach_m_reported"]) * meta["up_share"] * meta["w25_34_share"], 2)
        fit_score = round((mock_target_reach_m * 40 + meta["editorial_trust"] * 30) - meta["mock_cpm_inr"] * 0.2, 1)

        eligible.append({
            "entity_id": row["entity_id"],
            "parent": row["parent_publisher"],
            "site_or_app": row["site_or_app"],
            "channel": row["device_channel"],
            "floor_inr": floor,
            "mock_est_cpm": meta["mock_cpm_inr"],
            "mock_up_w25_34_m": mock_target_reach_m,
            "direct_ssps": row["ads_txt_direct_count"],
            "fit_score": fit_score,
        })

    eligible.sort(key=lambda item: float(item["fit_score"]), reverse=True)

    print("=== PLANNER QUERY: \"Hindi news, mobile, Uttar Pradesh, women 25-34, floor <= Rs 100\" ===")
    print("NOTE: mock_est_cpm & mock_up_w25_34_m use illustrative mock weights to show")
    print("      console ranking logic only -- NOT measured UP Women 25-34 traffic.\n")
    print("[RANKED ELIGIBLE SUPPLY]")
    print_table(
        ["entity_id", "parent", "site_or_app", "channel", "floor_inr", "mock_est_cpm", "mock_up_w25_34_m", "direct_ssps", "fit_score"],
        [[e[k] for k in ("entity_id", "parent", "site_or_app", "channel", "floor_inr", "mock_est_cpm", "mock_up_w25_34_m", "direct_ssps", "fit_score")] for e in eligible],
    )
    print("\n[TRANSPARENTLY EXCLUDED FROM DEFAULT VIEW]")
    print_table(["entity_id", "site_or_app", "reason"], excluded)


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd == "audit-raw":
        audit_raw_data()
    elif cmd == "verify-live":
        verify_live_domains()
    elif cmd == "search":
        run_planner_search()
    elif cmd == "all":
        audit_raw_data()
        print()
        verify_live_domains()
        print()
        run_planner_search()
    else:
        print(f"Unknown command '{cmd}'. Use: audit-raw | verify-live | search | all")
        sys.exit(1)


if __name__ == "__main__":
    main()
