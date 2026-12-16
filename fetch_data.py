"""Download country-level data from the World Bank API (free, CC BY 4.0).

Returns a DataFrame: index = year (int), columns = country names, values = float.
Regional aggregates ("World", "South Asia", ...) are removed.
Responses are cached in data_cache/ so re-runs don't hit the API again.
"""
import json
import os
import time

import pandas as pd
import requests

API = "https://api.worldbank.org/v2"
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "data_cache")

# World Bank names -> names viewers recognise
FRIENDLY = {
    "Russian Federation": "Russia",
    "Korea, Rep.": "South Korea",
    "Korea, Dem. People's Rep.": "North Korea",
    "Iran, Islamic Rep.": "Iran",
    "Egypt, Arab Rep.": "Egypt",
    "Turkiye": "Turkey",
    "Viet Nam": "Vietnam",
    "Hong Kong SAR, China": "Hong Kong",
    "Macao SAR, China": "Macao",
    "Venezuela, RB": "Venezuela",
    "Slovak Republic": "Slovakia",
    "Kyrgyz Republic": "Kyrgyzstan",
    "Lao PDR": "Laos",
    "Yemen, Rep.": "Yemen",
    "Congo, Dem. Rep.": "DR Congo",
    "Congo, Rep.": "Congo",
    "Gambia, The": "Gambia",
    "Bahamas, The": "Bahamas",
    "Micronesia, Fed. Sts.": "Micronesia",
    "Brunei Darussalam": "Brunei",
    "Syrian Arab Republic": "Syria",
    "Cote d'Ivoire": "Ivory Coast",
    "Bosnia and Herzegovina": "Bosnia",
    "United Arab Emirates": "UAE",
    "Trinidad and Tobago": "Trinidad & Tobago",
    "West Bank and Gaza": "Palestine",
    "Somalia, Fed. Rep.": "Somalia",
    "Puerto Rico (US)": "Puerto Rico",
    "Central African Republic": "Central African Rep.",
    "Iran, Islamic Rep. of": "Iran",
    "Turks and Caicos Islands": "Turks & Caicos",
    "St. Vincent and the Grenadines": "St. Vincent",
    "Sao Tome and Principe": "Sao Tome",
}


def _get(url, params):
    last_err = None
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, timeout=90)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # network hiccup / rate limit
            last_err = e
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"World Bank API failed: {last_err}")


def real_countries():
    """iso3 -> name, excluding regional/income aggregates."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, "countries.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    data = _get(f"{API}/country", {"format": "json", "per_page": 500})
    out = {c["id"]: c["name"] for c in data[1] if c["region"]["value"] != "Aggregates"}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    return out


def indicator(code, start, end):
    """Wide DataFrame (year x country) for one World Bank indicator."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{code}_{start}_{end}.csv")
    if os.path.exists(path):
        df = pd.read_csv(path, index_col=0)
        df.index = df.index.astype(int)
        return df

    countries = real_countries()
    rows, page = [], 1
    while True:
        data = _get(
            f"{API}/country/all/indicator/{code}",
            {"format": "json", "per_page": 20000, "date": f"{start}:{end}", "page": page},
        )
        if len(data) < 2 or data[1] is None:
            raise RuntimeError(f"No data returned for indicator {code}: {data[0]}")
        meta, recs = data[0], data[1]
        for r in recs:
            iso = r.get("countryiso3code")
            if iso in countries and r["value"] is not None:
                rows.append((int(r["date"]), countries[iso], float(r["value"])))
        if page >= int(meta.get("pages", 1)):
            break
        page += 1

    long = pd.DataFrame(rows, columns=["year", "country", "value"])
    df = long.pivot_table(index="year", columns="country", values="value").sort_index()
    df.to_csv(path)
    return df


def prepare(df, min_coverage=0.85):
    """Rename countries, trim years with patchy coverage, fill gaps."""
    df = df.rename(columns=FRIENDLY)
    counts = df.notna().sum(axis=1)
    good = counts[counts >= min_coverage * counts.max()].index
    df = df.loc[good.min(): good.max()]
    return df.ffill().fillna(0.0)
