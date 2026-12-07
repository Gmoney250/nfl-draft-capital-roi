"""
Goals Index v2: the Fremian Index rebuilt around an applicant's stated goals.

Why a new index instead of re-weighting Fremian:
  The Fremian Index scores whole schools on general quality. The goals this index
  is built for are narrower:
    - a career in quant trading, investment banking, stats/data or a startup
    - smart-but-normal, athletic, social people; soccer you can play most of the year
    - freedom to build things, intern and run clubs instead of being stuck studying
    - good food, a good gym, warm weather, reasonably close to home
  None of the 17 Fremian sub-scores measures an IB or quant pipeline, curriculum
  freedom, sports culture, distance from home or admission odds. This index adds
  them, and replaces my estimates with MEASURED federal data where it exists.

Data sources, by confidence:
  MEASURED  College Scorecard (data/scorecard.json, fetched by scorecard_fetch.py):
            earnings 1 yr after graduation for Econ/Stats/Math/Finance majors,
            median earnings 10 yrs after entry, SAT/ACT, retention, % women,
            admission rate, campus lat/lon. Earnings cover federal-aid recipients only.
  ESTIMATE  Fremian sub-scores (social, attractiveness, food, gym, city, alumni).
  ESTIMATE  OVERLAY below: IB pipeline, quant pipeline, startup/VC ecosystem,
            sports/athletic culture, curriculum freedom, free time. These are my
            judgments from recruiting reputation, not counted data. To replace them
            with counts: on each school's LinkedIn page open Alumni, search a firm
            (Jane Street, Citadel, Goldman Sachs, Evercore), filter to graduation
            years 2021-2025, and divide by undergrad class size.

Pillars (default profile):
  CAREER   40   my-major earnings (measured) 25, IB 20, quant 15, startup 12,
                alumni 10, stats/DS program 10, all-major 10-yr earnings (measured) 8
  LIFE     30   social vibrancy 25, sports/athletic culture 25, smart peers (SAT,
                measured) 15, attractiveness 10, dating culture 10, gender ratio
                (measured) 5, happiness (half retention rate, measured) 10
  FREEDOM  10   curriculum freedom 50, free time (inverse of grind/deflation) 50
  PLACE    15   food 35, weather 30, city 20, gym 15
  HOME      0   distance from home (measured; off by default, the applicant
                said it doesn't matter)

Admission odds are deliberately NOT in the fit score. They feed a separate
Monte Carlo that answers "is this application worth sending, given the schools
I already applied to?"

Personal inputs (home location, where you applied, which round) live in
applicant.json, which is gitignored. applicant.example.json shows the format;
without applicant.json the example is used.

Usage:
  python3 goals_index.py                  # default profile
  python3 goals_index.py --profile quant  # quant | ib | life | default
"""

import argparse
import csv
import json
import math
import os
import random
from typing import Dict, List

from fremian_index import RAW_DATA, WEATHER, University, compute_scores

HERE = os.path.dirname(os.path.abspath(__file__))
_APPLICANT_FILE = os.path.join(HERE, "applicant.json")
if not os.path.exists(_APPLICANT_FILE):
    _APPLICANT_FILE = os.path.join(HERE, "applicant.example.json")
APPLICANT = json.load(open(_APPLICANT_FILE))
HOME_LATLON = tuple(APPLICANT["home_latlon"])
HOME_STATE = APPLICANT["home_state"]

# ── Profiles: pillar weights and sub-weights ─────────────────────────────────
PROFILES = {
    "default": {"career": 40, "life": 30, "freedom": 10, "place": 15, "home": 0,
                "career_sub": {"major_earn": 25, "ib": 20, "quant": 15, "startup": 12,
                               "alumni": 10, "stats_ds": 10, "earn10": 8}},
    "quant":   {"career": 50, "life": 25, "freedom": 5, "place": 15, "home": 0,
                "career_sub": {"major_earn": 25, "ib": 10, "quant": 30, "startup": 8,
                               "alumni": 8, "stats_ds": 12, "earn10": 7}},
    "ib":      {"career": 50, "life": 25, "freedom": 5, "place": 15, "home": 0,
                "career_sub": {"major_earn": 25, "ib": 35, "quant": 8, "startup": 8,
                               "alumni": 12, "stats_ds": 5, "earn10": 7}},
    "life":    {"career": 25, "life": 40, "freedom": 15, "place": 15, "home": 0,
                "career_sub": {"major_earn": 25, "ib": 20, "quant": 15, "startup": 12,
                               "alumni": 10, "stats_ds": 10, "earn10": 8}},
}
# v2: smart peers and happiness now lean on measured data (SAT/ACT, retention);
# attractiveness cut to 10 (unmeasurable); gender ratio (measured) added at 5.
LIFE_SUB = {"social_vibrancy": 25, "sports": 25, "peer_intellectual_caliber": 15,
            "peer_attractiveness": 10, "dating_social_culture": 10, "women_score": 5,
            "life_satisfaction": 10}
FREEDOM_SUB = {"curric": 50, "timefree": 50}
PLACE_SUB = {"food": 35, "weather": 30, "city_quality": 20, "gym_quality": 15}

# ── Estimate overlay ─────────────────────────────────────────────────────────
# (ib_pipeline, quant_pipeline, startup_vc, sports_culture, curriculum_freedom, free_time)
# 0-100. Schools not listed get values derived from their Fremian sub-scores.
OVERLAY = {
    "Harvard University":              (92, 95, 92, 60, 72, 85),
    "Princeton University":            (88, 94, 74, 62, 68, 55),
    "Yale University":                 (88, 84, 78, 58, 72, 82),
    "Columbia University":             (92, 88, 80, 45, 40, 60),
    "University of Pennsylvania":      (98, 86, 86, 65, 62, 65),
    "Cornell University":               (88, 87, 78, 68, 68, 55),
    "Dartmouth College":               (86, 74, 72, 75, 72, 65),
    "Brown University":                (80, 78, 76, 55, 100, 85),
    "MIT":                             (75, 99, 95, 40, 55, 35),
    "Stanford University":             (82, 92, 100, 85, 75, 80),
    "Caltech":                         (40, 90, 80, 25, 35, 25),
    "Duke University":                 (90, 80, 80, 92, 78, 70),
    "Northwestern University":         (85, 80, 78, 75, 70, 60),
    "Georgetown University":           (88, 62, 66, 76, 55, 65),
    "Vanderbilt University":           (84, 66, 70, 82, 75, 72),
    "Rice University":                 (70, 75, 70, 50, 70, 68),
    "Washington University in St. Louis": (76, 72, 70, 45, 75, 60),
    "Emory University":                (78, 58, 62, 40, 70, 70),
    "Notre Dame University":           (86, 65, 64, 95, 55, 68),
    "Tufts University":                (68, 64, 64, 45, 70, 68),
    "Boston College":                  (82, 55, 60, 80, 55, 68),
    "Boston University":               (64, 62, 66, 55, 68, 65),
    "University of Chicago":           (88, 90, 76, 40, 45, 45),
    "Carnegie Mellon University":      (70, 93, 80, 35, 60, 40),
    "Johns Hopkins University":        (68, 74, 66, 45, 70, 40),
    "University of Southern California": (80, 66, 82, 92, 70, 75),
    "New York University":             (90, 80, 76, 35, 65, 65),
    "Northeastern University":         (62, 62, 72, 45, 70, 62),
    "Harvey Mudd College":             (45, 85, 70, 30, 50, 30),
    "Case Western Reserve University": (50, 62, 58, 35, 70, 55),
    "Wake Forest University":          (74, 50, 58, 82, 65, 55),
    "Lehigh University":               (68, 58, 58, 60, 70, 60),
    "Tulane University":               (64, 50, 58, 70, 70, 78),
    "Williams College":                (76, 74, 62, 65, 80, 60),
    "Amherst College":                 (76, 70, 62, 60, 98, 70),
    "Swarthmore College":              (66, 72, 58, 40, 75, 45),
    "Bowdoin College":                 (70, 62, 58, 60, 80, 65),
    "Middlebury College":              (70, 58, 58, 65, 75, 65),
    "Colgate University":              (68, 55, 55, 70, 70, 62),
    "Hamilton College":                (70, 58, 55, 60, 98, 65),
    "Davidson College":                (70, 58, 55, 70, 70, 55),
    "Pomona College":                  (68, 68, 64, 55, 75, 68),
    "Claremont McKenna College":       (80, 66, 62, 60, 65, 70),
    "University of California, Berkeley": (80, 88, 88, 75, 65, 50),
    "UCLA":                            (72, 74, 78, 88, 65, 68),
    "University of Michigan":          (90, 80, 80, 95, 75, 65),
    "University of Virginia":          (88, 68, 68, 88, 75, 70),
    "University of North Carolina at Chapel Hill": (78, 62, 66, 92, 72, 70),
    "University of Wisconsin-Madison": (66, 70, 64, 92, 72, 68),
    "Georgia Institute of Technology": (62, 82, 80, 75, 60, 40),
    "University of Illinois Urbana-Champaign": (70, 82, 76, 85, 70, 58),
    "University of California, San Diego": (55, 72, 66, 35, 65, 55),
    "University of California, Santa Barbara": (55, 62, 58, 60, 70, 75),
    "University of Texas at Austin":   (86, 78, 78, 92, 70, 65),
    "Texas A&M University":            (62, 62, 60, 95, 70, 65),
    "Ohio State University":           (60, 58, 62, 95, 72, 70),
    "Penn State University":           (62, 60, 60, 94, 72, 70),
    "Purdue University":               (55, 72, 66, 85, 62, 55),
    "University of Florida":           (60, 60, 66, 94, 70, 72),
    "Florida State University":        (52, 48, 52, 88, 72, 75),
    "University of Georgia":           (62, 52, 58, 95, 72, 72),
    "Indiana University Bloomington":  (82, 55, 60, 88, 70, 75),   # Kelley + IB Workshop
    "University of Maryland":          (60, 72, 66, 80, 70, 62),
    "University of Miami":             (58, 50, 62, 84, 70, 75),
    "Babson College":                  (62, 45, 88, 40, 55, 72),
    "Bentley University":              (60, 40, 62, 45, 60, 70),
    "Southern Methodist University":   (70, 50, 62, 75, 70, 72),
    "Brigham Young University":        (66, 58, 78, 80, 60, 65),
    "Fordham University":              (70, 52, 56, 50, 55, 65),
    "Villanova University":            (72, 50, 56, 75, 60, 68),
    "University of Richmond":          (68, 50, 55, 65, 70, 65),
    "College of William & Mary":       (70, 58, 55, 60, 70, 60),
    "Bucknell University":             (68, 50, 52, 65, 70, 62),
    "Rutgers University":              (55, 62, 58, 80, 70, 68),
    "Stony Brook University":          (45, 66, 52, 45, 70, 62),
    "Pepperdine University":           (60, 45, 55, 55, 65, 72),
    "Santa Clara University":          (58, 55, 72, 55, 68, 70),
    "Texas Christian University":      (58, 45, 55, 85, 70, 72),
    "Baylor University":               (55, 45, 52, 85, 65, 70),
}
# Big-time sports schools not in OVERLAY: sports culture only, rest derived.
SPORTS_ONLY = {
    "University of Alabama": 95, "Auburn University": 94, "Louisiana State University": 95,
    "University of Tennessee": 93, "Clemson University": 93, "University of South Carolina": 90,
    "University of Arkansas": 90, "University of Missouri": 85, "University of Kentucky": 88,
    "University of Oklahoma": 92, "University of Iowa": 88, "University of Nebraska-Lincoln": 90,
    "Michigan State University": 92, "University of Minnesota": 82, "University of Arizona": 85,
    "Arizona State University": 88, "University of Colorado Boulder": 82, "University of Oregon": 85,
    "University of Washington": 85, "Virginia Tech": 90, "Iowa State University": 85,
    "University of Kansas": 85, "Kansas State University": 85, "Oklahoma State University": 85,
    "Mississippi State University": 88, "West Virginia University": 85,
    "North Carolina State University": 88, "University of Pittsburgh": 80,
    "University of Connecticut": 85, "Syracuse University": 85, "Gonzaga University": 80,
}
# Stats / data-science program strength for undergrads (estimate: research reputation
# plus applied undergrad offerings). Schools not listed get a value derived from peer caliber.
STATS_DS = {
    "Stanford University": 98, "University of California, Berkeley": 95, "Harvard University": 92,
    "Carnegie Mellon University": 92, "University of Chicago": 92, "Duke University": 90,
    "MIT": 88, "University of Pennsylvania": 85, "Columbia University": 85,
    "University of Michigan": 85, "Cornell University": 85, "University of Washington": 85,
    "Yale University": 82, "University of Wisconsin-Madison": 82, "Georgia Institute of Technology": 82,
    "University of Illinois Urbana-Champaign": 82, "Princeton University": 80,
    "University of North Carolina at Chapel Hill": 80, "North Carolina State University": 80,
    "UCLA": 80, "Johns Hopkins University": 80, "University of Texas at Austin": 80,
    "Rice University": 78, "Purdue University": 78, "New York University": 78,
    "University of California, San Diego": 76, "Northwestern University": 75,
    "University of Virginia": 75, "University of Southern California": 75, "Ohio State University": 75,
    "Texas A&M University": 75, "Virginia Tech": 75, "University of Minnesota": 75,
    "Washington University in St. Louis": 74, "Brown University": 72, "Notre Dame University": 72,
    "Emory University": 72, "University of Florida": 72, "Harvey Mudd College": 72,
    "Rutgers University": 72, "Penn State University": 72, "University of Maryland": 72,
    "Vanderbilt University": 70, "Boston University": 70, "Indiana University Bloomington": 70,
    "Williams College": 70, "Iowa State University": 70, "University of Georgia": 70,
    "Dartmouth College": 65, "Tufts University": 65, "Amherst College": 65, "Pomona College": 65,
    "Swarthmore College": 65, "Wake Forest University": 62, "Georgetown University": 60,
    "Boston College": 60, "Tulane University": 60, "Claremont McKenna College": 60,
    "University of Miami": 58, "Southern Methodist University": 55, "Babson College": 45,
}
# Women's colleges: not open to this applicant (they were silently ranked before)
WOMENS_COLLEGES = {"Wellesley College", "Smith College", "Mount Holyoke College",
                   "Bryn Mawr College", "Barnard College", "Scripps College", "Spelman College"}

# Fremian WEATHER gaps (these silently defaulted to 58 before)
WEATHER_FILL = {"University of Illinois Urbana-Champaign": 44,
                "United States Military Academy (West Point)": 45,
                "United States Naval Academy": 60}
# A 5-year service obligation after graduation rules these out for these goals
EXCLUDE = {"United States Military Academy (West Point)", "United States Naval Academy",
           "United States Air Force Academy"} | WOMENS_COLLEGES

# ── The applicant's list (from applicant.json) ───────────────────────────────
SUBMITTED: Dict[str, str] = APPLICANT["submitted"]        # name -> round
NOT_SUBMITTED: List[str] = APPLICANT["not_submitted"]
ED1 = next((n for n, r in SUBMITTED.items() if r == "ED1"), None)
# Approximate remaining deadlines (verify on each school's site)
DEADLINES = {
    "Harvard University": "RD ~Jan 1", "Princeton University": "RD ~Jan 1",
    "Yale University": "RD ~Jan 2", "University of Pennsylvania": "RD ~Jan 5",
    "Dartmouth College": "RD ~Jan 2", "Stanford University": "RD ~Jan 5",
    "MIT": "RD ~Jan 5 (own app)", "Northwestern University": "RD ~Jan 2",
    "Carnegie Mellon University": "RD ~Jan 4", "Georgetown University": "RD ~Jan 10 (own app)",
    "Notre Dame University": "RD ~Jan 1", "Cornell University": "RD ~Jan 2",
    "Columbia University": "RD ~Jan 1", "Brown University": "RD ~Jan 1",
    "Rice University": "ED2/RD Jan 4", "Washington University in St. Louis": "ED2/RD ~Jan 4",
    "Claremont McKenna College": "ED2/RD ~Jan 5", "Wake Forest University": "ED2 ~Jan 1",
    "Emory University": "ED2 Jan 1", "Boston College": "ED2/RD ~Jan 1",
    "New York University": "ED2 Jan 1", "Vanderbilt University": "ED2 Jan 1",
    "University of Miami": "ED2 Jan 5", "Tulane University": "ED2 Jan 15",
    "University of Chicago": "ED2 switch by Jan 15 if EA-deferred",
    "University of North Carolina at Chapel Hill": "RD ~Jan 15",
    "Southern Methodist University": "RD ~Jan 15",
}
# Common App: 20 colleges per cycle; submitted ones keep their slot even if withdrawn.
COMMON_APP_LIMIT = 20
OWN_PORTAL = {"MIT", "Georgetown University"}   # don't use a Common App slot

# Regular deadlines that passed before 2026-12-07 (UC system Nov 30, ApplyTexas Dec 1)
CLOSED = {"University of California, Berkeley", "UCLA", "University of California, San Diego",
          "University of California, Santa Barbara", "University of California, Davis",
          "University of California, Irvine", "University of Texas at Austin",
          "Texas A&M University"}

ROUND_BOOST = {"ED1": 2.3, "ED2": 1.8, "EA": 1.25, "RD": 1.0}
APPLICANT_K = 2.2        # strength of this profile vs. a typical applicant (see admit_prob)
IN_STATE_K = 6.0         # FL publics: in-state + top-decile stats
OOS_PUBLIC = 0.7         # out-of-state penalty at selective publics


def clip(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def pct_rank(values: Dict[str, float]) -> Dict[str, float]:
    """Percentile rank 0-100 among schools that have the value."""
    items = sorted((v, k) for k, v in values.items() if v is not None)
    n = len(items)
    return {k: 100.0 * i / (n - 1) for i, (v, k) in enumerate(items)} if n > 1 else {}


def haversine_mi(a, b) -> float:
    (la1, lo1), (la2, lo2) = [(math.radians(x), math.radians(y)) for x, y in (a, b)]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def distance_score(miles: float) -> float:
    """100 within 250 mi of home, 0 at 3,000 mi, log-linear in between."""
    if miles <= 250:
        return 100.0
    return clip(100 * (1 - (math.log(miles) - math.log(250)) / (math.log(3000) - math.log(250))))


def admit_prob(rate: float, state: str, public: bool, rnd: str = "RD") -> float:
    """Rough P(admit). Treats this applicant as k independent 'draws' of a typical
    applicant's chance (k=2.2 for a 36 ACT / most-rigorous-curriculum / national-awards
    profile), with a round multiplier on the base rate. Crude on purpose: it ignores
    essays, hooks beyond the profile, and institutional priorities."""
    if rate is None:
        return float("nan")
    base = min(0.9, rate * ROUND_BOOST.get(rnd, 1.0))
    if public and state == HOME_STATE:
        k = IN_STATE_K
    else:
        k = APPLICANT_K
        if public and rate < 0.4:
            base *= OOS_PUBLIC
    return 1 - (1 - base) ** k


def build(profile: str = "default") -> List[dict]:
    W = PROFILES[profile]
    sc = json.load(open(os.path.join(HERE, "data", "scorecard.json")))["schools"]
    unis = compute_scores([University(**d) for d in RAW_DATA])
    by = {u.name: u for u in unis if u.name not in EXCLUDE}

    # measured → percentile 0-100
    def major_earn(rec):
        m, w = rec.get("majors", {}), {"econ": .4, "stats": .3, "math": .15, "finance": .15}
        got = [(w[k], (m.get(k) or {}).get("earn_1yr")) for k in w]
        got = [(a, b) for a, b in got if b]
        return sum(a * b for a, b in got) / sum(a for a, _ in got) if got else None

    raw_major = {n: major_earn(sc.get(n, {})) for n in by}
    raw_e10 = {n: sc.get(n, {}).get("latest.earnings.10_yrs_after_entry.median") for n in by}
    p_major, p_e10 = pct_rank(raw_major), pct_rank(raw_e10)
    p_sat = pct_rank({n: sc.get(n, {}).get("latest.admissions.sat_scores.average.overall") for n in by})
    p_act = pct_rank({n: sc.get(n, {}).get("latest.admissions.act_scores.midpoint.cumulative") for n in by})
    p_ret = pct_rank({n: sc.get(n, {}).get("latest.student.retention_rate.four_year.full_time") for n in by})

    rows = []
    for n, u in by.items():
        rec = sc.get(n, {})
        ov = OVERLAY.get(n)
        if ov:
            ib, quant, startup, sports, curric, timefree = ov
            est_src = "overlay"
        else:
            ib = clip(0.6 * u.career_placement + 0.4 * u.alumni_impact - 22, 30, 75)
            quant = clip(0.7 * u.peer_intellectual_caliber - 10, 25, 70)
            startup = clip(0.5 * u.alumni_impact + 0.5 * u.city_quality - 20, 30, 70)
            sports = SPORTS_ONLY.get(n, clip(0.9 * u.social_vibrancy, 30, 90))
            curric, timefree = 70, 65
            est_src = "derived"
        weather = WEATHER_FILL.get(n, WEATHER.get(n, 58.0))
        stats_ds = STATS_DS.get(n, clip(0.7 * u.peer_intellectual_caliber - 5, 30, 75))
        # measured where available, else the Fremian estimate
        caliber = p_sat.get(n, p_act.get(n, u.peer_intellectual_caliber))
        happy = 0.5 * p_ret.get(n, u.life_satisfaction) + 0.5 * u.life_satisfaction
        women = rec.get("latest.student.demographics.women")
        women_score = clip((women - 0.40) / 0.20 * 100) if women is not None else 50.0
        # measured with fallback to the Fremian estimate if the government data is missing
        major_pct = p_major.get(n, p_e10.get(n, u.median_earnings))
        e10_pct = p_e10.get(n, u.median_earnings)
        lat, lon = rec.get("lat"), rec.get("lon")
        miles = haversine_mi(HOME_LATLON, (lat, lon)) if lat is not None else None
        home = distance_score(miles) if miles is not None else 50.0

        cs = W["career_sub"]
        career = (cs["major_earn"] * major_pct + cs["ib"] * ib + cs["quant"] * quant
                  + cs["startup"] * startup + cs["alumni"] * u.alumni_impact
                  + cs["stats_ds"] * stats_ds + cs["earn10"] * e10_pct) / sum(cs.values())
        life_vals = {"social_vibrancy": u.social_vibrancy, "sports": sports,
                     "peer_intellectual_caliber": caliber,
                     "peer_attractiveness": u.peer_attractiveness,
                     "dating_social_culture": u.dating_social_culture,
                     "women_score": women_score, "life_satisfaction": happy}
        life = sum(LIFE_SUB[k] * v for k, v in life_vals.items()) / 100
        freedom = (FREEDOM_SUB["curric"] * curric + FREEDOM_SUB["timefree"] * timefree) / 100
        place = (PLACE_SUB["food"] * u.food_quality_score + PLACE_SUB["weather"] * weather
                 + PLACE_SUB["city_quality"] * u.city_quality
                 + PLACE_SUB["gym_quality"] * u.gym_quality) / 100
        wsum = W["career"] + W["life"] + W["freedom"] + W["place"] + W["home"]
        fit = (W["career"] * career + W["life"] * life + W["freedom"] * freedom
               + W["place"] * place + W["home"] * home) / wsum

        rate = rec.get("latest.admissions.admission_rate.overall")
        public = u.type == "Public"
        rnd = SUBMITTED.get(n, "RD")
        rows.append({
            "name": n, "state": u.state, "type": u.type, "fit": round(fit, 2),
            "career": round(career, 1), "life": round(life, 1), "freedom": round(freedom, 1),
            "place": round(place, 1), "home": round(home, 1),
            "ib": ib, "quant": quant, "startup": startup, "sports": sports,
            "curric": curric, "timefree": timefree, "estimate_source": est_src,
            "major_earn_1yr_usd": round(raw_major[n]) if raw_major[n] else "",
            "earn_10yr_usd": raw_e10[n] or "",
            "admit_rate": rate, "miles_from_home": round(miles) if miles else "",
            "net_price_usd": rec.get("latest.cost.avg_net_price.private")
                             or rec.get("latest.cost.avg_net_price.public") or "",
            "p_admit": round(admit_prob(rate, u.state, public, rnd), 3) if rate else "",
            "major_pct": round(major_pct, 1), "e10_pct": round(e10_pct, 1),
            "alumni": u.alumni_impact, "social_vibrancy": u.social_vibrancy,
            "peer_intellectual_caliber": round(caliber, 1),
            "peer_attractiveness": u.peer_attractiveness,
            "dating_social_culture": u.dating_social_culture,
            "women_score": round(women_score, 1), "women_pct": women,
            "life_satisfaction": round(happy, 1), "stats_ds": stats_ds,
            "sat_avg": rec.get("latest.admissions.sat_scores.average.overall"),
            "retention": rec.get("latest.student.retention_rate.four_year.full_time"),
            "food": u.food_quality_score,
            "weather": weather, "city_quality": u.city_quality, "gym_quality": u.gym_quality,
            "public": public,
            "econ_1yr_usd": ((rec.get("majors") or {}).get("econ") or {}).get("earn_1yr") or "",
            "stats_1yr_usd": ((rec.get("majors") or {}).get("stats") or {}).get("earn_1yr") or "",
            "status": ("submitted " + SUBMITTED[n]) if n in SUBMITTED
                      else ("on list, not submitted" if n in NOT_SUBMITTED else ""),
            "deadline": DEADLINES.get(n, ""),
        })
    rows.sort(key=lambda r: r["fit"], reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


# ── "Is it worth applying?" Monte Carlo ──────────────────────────────────────
N_SIMS = 8000
_Z: List[float] = []
_ADM: Dict[tuple, int] = {}


def _admitted_mask(name: str, p: float) -> int:
    """Bitmask over N_SIMS simulated cycles of when `name` admits you.
    Common random numbers: each school's draws depend only on its own name, and one
    shared factor z per cycle (same applicant, same essays) moves every school together.
    So comparing two lists differs only by the schools that changed, not by noise."""
    if not _Z:
        r = random.Random(7)
        _Z.extend(r.gauss(0, 1) * 0.8 for _ in range(N_SIMS))
    key = (name, round(p, 6))
    if key not in _ADM:
        r, lg, m = random.Random("u:" + name), math.log(p / (1 - p)), 0
        for i in range(N_SIMS):
            if r.random() < 1 / (1 + math.exp(-(lg + _Z[i]))):
                m |= 1 << i
        _ADM[key] = m
    return _ADM[key]


def simulate(rows: List[dict], apps: List[str], ed2: str = None, detail: bool = False, **_):
    """Expected fit of the school you end up attending. The ED1 school is binding, then the
    ED2 school if any, then the best-fit school that admits you."""
    by = {r["name"]: r for r in rows}
    rem, tot, dist = (1 << N_SIMS) - 1, 0.0, {}

    def take(n: str, p: float) -> None:
        nonlocal rem, tot
        if p in ("", None) or not 0 < p < 1:
            return
        m = _admitted_mask(n, p) & rem
        c = bin(m).count("1")
        tot += by[n]["fit"] * c
        dist[n] = c
        rem &= ~m

    if ED1 in apps:
        take(ED1, by[ED1]["p_admit"])
    if ed2:
        r = by[ed2]
        take(ed2, admit_prob(r["admit_rate"], r["state"], r["type"] == "Public", "ED2"))
    for n in sorted((a for a in apps if a not in (ED1, ed2)),
                    key=lambda a: by[a]["fit"], reverse=True):
        take(n, by[n]["p_admit"])
    ev = tot / N_SIMS
    return (ev, {k: v / N_SIMS for k, v in dist.items()}) if detail else ev


def marginal_values(rows: List[dict]):
    names = {r["name"] for r in rows}
    base_apps = [n for n in SUBMITTED if n in names]
    base = simulate(rows, base_apps)
    adds = []
    for r in rows:
        n = r["name"]
        if n in SUBMITTED or n in CLOSED or r["p_admit"] in ("", None):
            continue
        adds.append((simulate(rows, base_apps + [n]) - base, n))
    adds.sort(reverse=True)
    # value of each application already sent: how much worse off without it
    keeps = sorted(((base - simulate(rows, [a for a in base_apps if a != n]), n)
                    for n in base_apps), reverse=True)
    return base, adds, keeps


def ed2_scenarios(rows: List[dict]) -> List[tuple]:
    """If the ED1 school says no: expected outcome for each binding ED2 choice."""
    by = {r["name"]: r for r in rows}
    rest = [n for n in SUBMITTED if n != ED1]
    plain = simulate(rows, rest)
    out = []
    for n in ["Vanderbilt University", "University of Chicago", "Rice University",
              "Washington University in St. Louis", "Wake Forest University",
              "Emory University", "University of Miami", "Tulane University",
              "Boston College", "New York University", "Claremont McKenna College"]:
        if n not in by or by[n]["admit_rate"] in ("", None):
            continue
        r = by[n]
        p = admit_prob(r["admit_rate"], r["state"], r["type"] == "Public", "ED2")
        out.append((simulate(rows, rest, ed2=n), p, n))
    out.sort(reverse=True)
    return plain, out


def plan_slots(rows: List[dict], k: int = None) -> List[tuple]:
    """Fill the open Common App slots greedily: each step adds the school that most
    raises expected fit given everything already chosen (so overlap is accounted for).
    Own-portal schools (MIT, Georgetown) are evaluated separately since they're free."""
    names = {r["name"] for r in rows}
    locked = [n for n in SUBMITTED if n in names]
    k = k if k is not None else COMMON_APP_LIMIT - len([n for n in locked if n not in OWN_PORTAL])
    pool = [r["name"] for r in sorted(rows, key=lambda r: r["fit"], reverse=True)
            if r["name"] not in SUBMITTED and r["name"] not in CLOSED
            and r["name"] not in OWN_PORTAL and r["p_admit"] not in ("", None)][:60]
    chosen, cur, steps = [], simulate(rows, locked), []
    for _ in range(k):
        best = max(pool, key=lambda n: simulate(rows, locked + chosen + [n], ))
        new = simulate(rows, locked + chosen + [best], )
        steps.append((best, new - cur))
        chosen.append(best); pool.remove(best); cur = new
    portal = [(n, simulate(rows, locked + chosen + [n], ) - cur) for n in OWN_PORTAL]
    return steps, portal, cur


def audit(rows: List[dict]) -> None:
    """Where the Fremian estimates disagree with measured government data."""
    sc = json.load(open(os.path.join(HERE, "data", "scorecard.json")))["schools"]
    unis = {u.name: u for u in compute_scores([University(**d) for d in RAW_DATA])}
    est = {n: u.median_earnings for n, u in unis.items() if n not in EXCLUDE}
    meas = {n: sc.get(n, {}).get("latest.earnings.10_yrs_after_entry.median") for n in est}
    pe, pm = pct_rank(est), pct_rank(meas)
    gaps = sorted(((pe[n] - pm[n], n) for n in pm), key=lambda t: abs(t[0]), reverse=True)
    print("\nAUDIT: Fremian 'median_earnings' estimate vs. measured 10-yr earnings (percentiles)")
    print("  + means my estimate was too HIGH vs. reality, - means too LOW")
    for g, n in gaps[:15]:
        print(f"  {g:+6.0f}  {n:40} measured ${meas[n]:,}")
    n = len(pm)
    xs, ys = [pe[k] for k in pm], [pm[k] for k in pm]
    mx, my = sum(xs) / n, sum(ys) / n
    r = (sum((a - mx) * (b - my) for a, b in zip(xs, ys))
         / math.sqrt(sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys)))
    print(f"  rank correlation, estimate vs. measured: {r:.2f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="default", choices=list(PROFILES))
    ap.add_argument("--audit", action="store_true", help="compare estimates to measured data")
    args = ap.parse_args()
    rows = build(args.profile)

    with open(os.path.join(HERE, f"goals_rankings_{args.profile}.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"\nGOALS INDEX v1  profile={args.profile}  ({len(rows)} schools)\n")
    print(f"{'#':>3}  {'fit':>5}  {'car':>5} {'life':>5} {'free':>5} {'plc':>5}  "
          f"{'admit%':>6} {'P(you)':>6}  school")
    for r in rows[:40]:
        tag = " ◀ " + r["status"] if r["status"] else ""
        ar = f"{100*r['admit_rate']:.0f}%" if r["admit_rate"] else "  -"
        pa = f"{100*r['p_admit']:.0f}%" if r["p_admit"] != "" else "  -"
        print(f"{r['rank']:>3}  {r['fit']:5.1f}  {r['career']:5.1f} {r['life']:5.1f} "
              f"{r['freedom']:5.1f} {r['place']:5.1f}  {ar:>6} {pa:>6}  {r['name']}{tag}")

    print("\nYOUR LIST")
    for r in rows:
        if r["status"]:
            pa = f"{100*r['p_admit']:.0f}%" if r["p_admit"] != "" else "-"
            print(f"  #{r['rank']:<4} fit {r['fit']:5.1f}  P(admit)≈{pa:>4}  {r['name']}  [{r['status']}]")

    base, adds, keeps = marginal_values(rows)
    print(f"\nWORTH APPLYING?  Expected fit of where you end up with current apps: {base:.2f}")
    print("Gain in expected fit from adding ONE more application (deadline still open):")
    for g, n in adds[:20]:
        r = next(x for x in rows if x["name"] == n)
        print(f"  +{g:5.2f}  {n:42} fit {r['fit']:5.1f}  P≈{100*r['p_admit']:3.0f}%  "
              f"{r['status'] or ''} {r['deadline']}")
    print("\nValue of each application already sent (loss in expected fit without it):")
    for g, n in keeps:
        print(f"  {g:5.2f}  {n}")

    plain, ed2 = ed2_scenarios(rows)
    print(f"\nIF {ED1} SAYS NO: expected fit with no ED2 = {plain:.2f}. With one binding ED2:")
    for ev, p, n in ed2:
        print(f"  {ev:6.2f}  ED2 {n:40} P(admit ED2)≈{100*p:3.0f}%")

    steps, portal, final = plan_slots(rows)
    print(f"\nCOMMON APP SLOT PLAN ({len(steps)} open slots; expected fit after = {final:.2f})")
    for i, (n, g) in enumerate(steps, 1):
        r = next(x for x in rows if x["name"] == n)
        print(f"  {i}. +{g:4.2f}  {n:42} fit {r['fit']:5.1f}  P≈{100*r['p_admit']:3.0f}%  "
              f"{'(already on your list) ' if n in NOT_SUBMITTED else ''}{r['deadline']}")
    print("  Own-portal schools on top of that (no slot used):")
    for n, g in portal:
        print(f"     +{g:4.2f}  {n}")

    print("\nSENSITIVITY: rank of your top schools under each profile")
    ranks = {pf: {r["name"]: r["rank"] for r in build(pf)} for pf in PROFILES}
    show = [r["name"] for r in rows if r["status"]][:12] + ["Notre Dame University",
            "Brown University", "Cornell University", "Rice University", "Wake Forest University"]
    print(f"  {'school':42}" + "".join(f"{pf:>9}" for pf in PROFILES))
    for n in show:
        print(f"  {n:42}" + "".join(f"{ranks[pf].get(n, '-'):>9}" for pf in PROFILES))
    if args.audit:
        audit(rows)
    print(f"\nWrote goals_rankings_{args.profile}.csv")


if __name__ == "__main__":
    main()
