"""
Pull MEASURED data from the U.S. Dept. of Education College Scorecard API
for every school in the Fremian Index, and cache it to data/scorecard.json.

What comes back is real reported data, not estimates:
  - admission rate, ACT/SAT midpoints, undergrad size
  - median earnings 6 and 10 years after entry (all majors)
  - median earnings 1 year after graduating, BY MAJOR, for
    Economics (45.06), Statistics (27.05), Mathematics (27.01),
    Finance (52.08), Computer Science (11.07)
  - average net price, sticker cost of attendance, in/out-of-state tuition
  - completion and retention rates, share of women, campus latitude/longitude

Auth: api.data.gov key, sent as X-Api-Key. In this cloud environment the
proxy injects it, so SCORECARD_API_KEY can be left unset. Locally:
  export SCORECARD_API_KEY=<your key>   (free at https://api.data.gov/signup)

Usage:  python3 scorecard_fetch.py      (about 25 requests; limit is 1,000/hour)
"""

import difflib
import json
import os
import re
import time
import urllib.parse
import urllib.request

from fremian_index import RAW_DATA

API = "https://api.data.gov/ed/collegescorecard/v1/schools"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "scorecard.json")

BASE_FIELDS = [
    "id", "school.name", "school.city", "school.state", "school.ownership",
    "location.lat", "location.lon", "latest.student.size",
    "latest.admissions.admission_rate.overall",
    "latest.admissions.act_scores.midpoint.cumulative",
    "latest.admissions.sat_scores.average.overall",
    "latest.earnings.6_yrs_after_entry.median",
    "latest.earnings.10_yrs_after_entry.median",
    "latest.cost.avg_net_price.public", "latest.cost.avg_net_price.private",
    "latest.cost.attendance.academic_year",
    "latest.cost.tuition.in_state", "latest.cost.tuition.out_of_state",
    "latest.completion.rate_suppressed.overall",
    "latest.student.retention_rate.four_year.full_time",
    "latest.student.demographics.women",
]

MAJORS = {"4506": "econ", "2705": "stats", "2701": "math", "5208": "finance", "1107": "cs"}

# Fremian names that don't match Scorecard's official names closely enough
ALIASES = {
    "MIT": "Massachusetts Institute of Technology",
    "Caltech": "California Institute of Technology",
    "UCLA": "University of California-Los Angeles",
    "University of California, Berkeley": "University of California-Berkeley",
    "University of California, San Diego": "University of California-San Diego",
    "University of California, Santa Barbara": "University of California-Santa Barbara",
    "University of California, Davis": "University of California-Davis",
    "University of California, Irvine": "University of California-Irvine",
    "Notre Dame University": "University of Notre Dame",
    "Penn State University": "Pennsylvania State University-Main Campus",
    "Ohio State University": "Ohio State University-Main Campus",
    "University of Michigan": "University of Michigan-Ann Arbor",
    "University of Minnesota": "University of Minnesota-Twin Cities",
    "Rutgers University": "Rutgers University-New Brunswick",
    "University of Pittsburgh": "University of Pittsburgh-Pittsburgh Campus",
    "Texas A&M University": "Texas A & M University-College Station",
    "Virginia Tech": "Virginia Polytechnic Institute and State University",
    "University of Washington": "University of Washington-Seattle Campus",
    "Sewanee: The University of the South": "The University of the South",
    "Purdue University": "Purdue University-Main Campus",
    "University of Maryland": "University of Maryland-College Park",
    "University of Tennessee": "The University of Tennessee-Knoxville",
    "University of Alabama": "The University of Alabama",
    "Louisiana State University": "Louisiana State University and Agricultural & Mechanical College",
    "University of Texas at Austin": "The University of Texas at Austin",
    "Arizona State University": "Arizona State University Campus Immersion",
    "University of Oklahoma": "University of Oklahoma-Norman Campus",
    "Oklahoma State University": "Oklahoma State University-Main Campus",
    "University of Missouri": "University of Missouri-Columbia",
    "University of New Mexico": "University of New Mexico-Main Campus",
    "University of Massachusetts Amherst": "University of Massachusetts-Amherst",
    "University of South Carolina": "University of South Carolina-Columbia",
    "Colorado State University": "Colorado State University-Fort Collins",
    "University of Colorado Boulder": "University of Colorado Boulder",
    "University at Buffalo": "University at Buffalo",
    "Stony Brook University": "Stony Brook University",
    "Indiana University Bloomington": "Indiana University-Bloomington",
    "University of Illinois Urbana-Champaign": "University of Illinois Urbana-Champaign",
    "United States Military Academy (West Point)": "United States Military Academy",
    "Trinity College": "Trinity College",
    "College of William & Mary": "William & Mary",
    "Brigham Young University": "Brigham Young University",
    "University of Wisconsin-Madison": "University of Wisconsin-Madison",
    "University of Nevada, Reno": "University of Nevada-Reno",
    "Columbia University": "Columbia University in the City of New York",
    "Florida A&M University": "Florida Agricultural and Mechanical University",
    "Tulane University": "Tulane University of Louisiana",
    "University of New Hampshire": "University of New Hampshire-Main Campus",
    "University of Virginia": "University of Virginia-Main Campus",
    "Georgia Institute of Technology": "Georgia Institute of Technology-Main Campus",
    "Wheaton College (MA)": "Wheaton College (Massachusetts)",
    "North Carolina State University": "North Carolina State University at Raleigh",
}


def get(params: dict) -> dict:
    headers = {"Accept": "application/json"}
    key = os.environ.get("SCORECARD_API_KEY")
    if key:
        headers["X-Api-Key"] = key
    url = API + "?" + urllib.parse.urlencode(params, safe=",.")
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # network hiccup / 5xx: back off and retry
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    return {}


def norm(s: str) -> str:
    s = s.lower().replace("&", "and").replace("-", " ").replace(",", " ")
    s = re.sub(r"\bthe\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def fetch_universe() -> list:
    rows, page = [], 0
    while True:
        d = get({
            "school.degrees_awarded.predominant": 3,
            "latest.student.size__range": "600..",
            "fields": ",".join(BASE_FIELDS),
            "per_page": 100, "page": page,
        })
        rows += d.get("results", [])
        total = d.get("metadata", {}).get("total", 0)
        page += 1
        if page * 100 >= total:
            return rows


def match(fremian: list, universe: list) -> tuple:
    """Match within the same state only (a fuzzy match across states once paired
    Georgia Tech with Florida Tech). Every non-exact match is printed for audit."""
    out, problems = {}, []
    for d in fremian:
        target = norm(ALIASES.get(d["name"], d["name"]))
        pool = [r for r in universe if r["school.state"] == d["state"]]
        exact = [r for r in pool if norm(r["school.name"]) == target]
        if exact:
            out[d["name"]] = max(exact, key=lambda r: r.get("latest.student.size") or 0)
            continue
        scored = sorted(((difflib.SequenceMatcher(None, target, norm(r["school.name"])).ratio(), r)
                         for r in pool), key=lambda t: t[0], reverse=True)
        if scored and scored[0][0] >= 0.9:
            out[d["name"]] = scored[0][1]
            print(f"  fuzzy {scored[0][0]:.2f}: {d['name']} -> {scored[0][1]['school.name']}")
        else:
            problems.append(d["name"])
    return out, problems


def fetch_majors(ids: list) -> dict:
    res = {}
    for i in range(0, len(ids), 20):
        chunk = ids[i:i + 20]
        d = get({
            "id": ",".join(map(str, chunk)),
            "latest.programs.cip_4_digit.code": ",".join(MAJORS),
            "fields": "id,latest.programs.cip_4_digit",
            "per_page": 100,
        })
        for r in d.get("results", []):
            m = {}
            for p in r.get("latest.programs.cip_4_digit") or []:
                if (p.get("credential") or {}).get("level") != 3 or p.get("code") not in MAJORS:
                    continue
                e1 = ((p.get("earnings") or {}).get("1_yr") or {}).get("overall_median_earnings")
                e4 = ((p.get("earnings") or {}).get("4_yr") or {}).get("overall_median_earnings")
                m[MAJORS[p["code"]]] = {"earn_1yr": e1, "earn_4yr": e4}
            res[r["id"]] = m
    return res


def main() -> None:
    universe = fetch_universe()
    print(f"Scorecard universe: {len(universe)} bachelor's institutions")
    matched, problems = match(RAW_DATA, universe)
    print(f"Matched {len(matched)}/{len(RAW_DATA)}; unmatched: {problems}")
    majors = fetch_majors([r["id"] for r in matched.values()])
    out = {}
    for name, r in matched.items():
        rec = {k.split(".", 1)[-1] if k.startswith(("school.", "location.")) else k: v
               for k, v in r.items()}
        rec["majors"] = majors.get(r["id"], {})
        out[name] = rec
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump({"source": "College Scorecard API (api.data.gov), fetched "
                   + time.strftime("%Y-%m-%d"), "schools": out}, f, indent=1, sort_keys=True)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
