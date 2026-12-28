"""Build the synthetic insurance database used by the demo.

Everything here is generated from a fixed random seed, so the database is
fully reproducible and contains no real people or company data.

Usage:
    python -m talk2db.sample_data            # writes data/insurance.db
    python -m talk2db.sample_data out.db     # custom path
"""
from __future__ import annotations

import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

SEED = 42
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "insurance.db"

PROVINCES = {
    "QC": ["Montreal", "Quebec City", "Laval", "Gatineau", "Sherbrooke"],
    "ON": ["Toronto", "Ottawa", "Mississauga", "Hamilton", "London"],
    "AB": ["Calgary", "Edmonton", "Red Deer", "Lethbridge"],
    "BC": ["Vancouver", "Victoria", "Surrey", "Kelowna"],
    "NS": ["Halifax", "Sydney"],
    "MB": ["Winnipeg", "Brandon"],
}
PROVINCE_WEIGHTS = {"QC": 30, "ON": 32, "AB": 14, "BC": 14, "NS": 5, "MB": 5}

FIRST_NAMES = [
    "Olivia", "Liam", "Emma", "Noah", "Charlotte", "William", "Amelia", "Lucas",
    "Sophia", "Benjamin", "Chloe", "Gabriel", "Zoe", "Thomas", "Lea", "Samuel",
    "Yasmine", "Adam", "Ines", "Mohamed", "Priya", "Arjun", "Mei", "Wei",
    "Sofia", "Mateo", "Hana", "Kenji", "Amara", "Kwame", "Elena", "Luca",
]
LAST_NAMES = [
    "Tremblay", "Gagnon", "Roy", "Cote", "Bouchard", "Gauthier", "Morin", "Lavoie",
    "Smith", "Brown", "Wilson", "Taylor", "Martin", "Anderson", "Campbell", "Singh",
    "Patel", "Chen", "Wang", "Nguyen", "Kim", "Haddad", "Benali", "Okafor",
    "Rossi", "Garcia", "Silva", "Kowalski", "Murphy", "MacDonald", "Leblanc", "Fortin",
]

PRODUCTS = {
    # product: (weight, base annual premium)
    "Auto": (50, 1450.0),
    "Home": (25, 1150.0),
    "Tenant": (15, 320.0),
    "Motorcycle": (10, 780.0),
}
PERILS = {
    "Auto": ["Collision", "Theft", "Glass", "Hail", "Liability"],
    "Motorcycle": ["Collision", "Theft", "Liability"],
    "Home": ["Water damage", "Fire", "Windstorm", "Theft", "Hail"],
    "Tenant": ["Water damage", "Theft", "Fire"],
}
# Product scaling keeps loss ratios in a realistic range (renters' claims are smaller, etc.)
PRODUCT_SEVERITY = {"Auto": 0.60, "Motorcycle": 0.55, "Home": 0.40, "Tenant": 0.13}
PERIL_SEVERITY = {
    "Collision": 6500, "Theft": 4200, "Glass": 650, "Hail": 3800, "Liability": 12000,
    "Water damage": 9000, "Fire": 35000, "Windstorm": 7000,
}
VEHICLES = {
    "Auto": [
        ("Toyota", "RAV4"), ("Toyota", "Corolla"), ("Honda", "Civic"), ("Honda", "CR-V"),
        ("Ford", "F-150"), ("Hyundai", "Elantra"), ("Mazda", "CX-5"), ("Tesla", "Model 3"),
        ("Subaru", "Outback"), ("Kia", "Sorento"),
    ],
    "Motorcycle": [
        ("Harley-Davidson", "Street Glide"), ("Honda", "Rebel 500"), ("Yamaha", "MT-07"),
        ("Kawasaki", "Ninja 400"), ("BMW", "R 1250 GS"),
    ],
}

SCHEMA = """
CREATE TABLE agents (
    agent_id    INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    province    TEXT NOT NULL,          -- two-letter code, e.g. 'QC'
    hire_date   TEXT NOT NULL           -- ISO date YYYY-MM-DD
);
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    province    TEXT NOT NULL,
    city        TEXT NOT NULL,
    birth_year  INTEGER NOT NULL,
    signup_date TEXT NOT NULL
);
CREATE TABLE policies (
    policy_id      INTEGER PRIMARY KEY,
    customer_id    INTEGER NOT NULL REFERENCES customers(customer_id),
    agent_id       INTEGER NOT NULL REFERENCES agents(agent_id),
    product        TEXT NOT NULL,       -- 'Auto', 'Home', 'Tenant', 'Motorcycle'
    start_date     TEXT NOT NULL,
    end_date       TEXT NOT NULL,
    annual_premium REAL NOT NULL,       -- CAD
    status         TEXT NOT NULL        -- 'active', 'expired', 'cancelled'
);
CREATE TABLE vehicles (
    vehicle_id INTEGER PRIMARY KEY,
    policy_id  INTEGER NOT NULL REFERENCES policies(policy_id),
    make       TEXT NOT NULL,
    model      TEXT NOT NULL,
    year       INTEGER NOT NULL
);
CREATE TABLE claims (
    claim_id       INTEGER PRIMARY KEY,
    policy_id      INTEGER NOT NULL REFERENCES policies(policy_id),
    claim_date     TEXT NOT NULL,
    peril          TEXT NOT NULL,
    status         TEXT NOT NULL,       -- 'open', 'closed', 'denied'
    amount_claimed REAL NOT NULL,       -- CAD
    amount_paid    REAL NOT NULL        -- CAD, 0 unless closed
);
CREATE INDEX idx_policies_customer ON policies(customer_id);
CREATE INDEX idx_claims_policy ON claims(policy_id);
"""

DATA_START = date(2022, 1, 1)
DATA_END = date(2025, 12, 31)


def _rand_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def build(path: Path = DEFAULT_PATH) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    rng = random.Random(SEED)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)

    provinces = list(PROVINCE_WEIGHTS)
    weights = list(PROVINCE_WEIGHTS.values())

    # Agents: a few per province
    agents = []
    agent_id = 1
    for prov in provinces:
        for _ in range(max(2, PROVINCE_WEIGHTS[prov] // 4)):
            name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
            hire = _rand_date(rng, date(2012, 1, 1), date(2023, 6, 30))
            agents.append((agent_id, name, prov, hire.isoformat()))
            agent_id += 1
    con.executemany("INSERT INTO agents VALUES (?,?,?,?)", agents)
    agents_by_prov: dict[str, list[int]] = {}
    for a in agents:
        agents_by_prov.setdefault(a[2], []).append(a[0])

    customers, policies, vehicles, claims = [], [], [], []
    policy_id = vehicle_id = claim_id = 1
    for customer_id in range(1, 2001):
        prov = rng.choices(provinces, weights)[0]
        city = rng.choice(PROVINCES[prov])
        birth_year = rng.randint(1950, 2004)
        signup = _rand_date(rng, DATA_START, date(2025, 6, 30))
        customers.append((customer_id, rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES),
                          prov, city, birth_year, signup.isoformat()))

        for _ in range(rng.choices([1, 2, 3], [60, 30, 10])[0]):
            product = rng.choices(list(PRODUCTS), [w for w, _ in PRODUCTS.values()])[0]
            base = PRODUCTS[product][1]
            age = 2025 - birth_year
            age_factor = 1.45 if age < 25 else (1.0 if age < 65 else 1.15)
            prov_factor = {"ON": 1.25, "AB": 1.15, "BC": 1.20}.get(prov, 1.0)
            premium = round(base * age_factor * prov_factor * rng.uniform(0.8, 1.25), 2)
            start = _rand_date(rng, signup, date(2025, 9, 30))
            end = start + timedelta(days=365)
            if rng.random() < 0.08:
                status = "cancelled"
                end = start + timedelta(days=rng.randint(30, 300))
            elif end < DATA_END:
                status = "expired"
            else:
                status = "active"
            policies.append((policy_id, customer_id, rng.choice(agents_by_prov[prov]), product,
                             start.isoformat(), end.isoformat(), premium, status))

            if product in VEHICLES:
                make, model = rng.choice(VEHICLES[product])
                vehicles.append((vehicle_id, policy_id, make, model, rng.randint(2008, 2025)))
                vehicle_id += 1

            # Claims: frequency varies by product
            freq = {"Auto": 0.35, "Motorcycle": 0.25, "Home": 0.22, "Tenant": 0.10}[product]
            n_claims = sum(rng.random() < freq for _ in range(2))
            for _ in range(n_claims):
                peril = rng.choice(PERILS[product])
                cdate = _rand_date(rng, start, min(end, DATA_END))
                claimed = round(PERIL_SEVERITY[peril] * PRODUCT_SEVERITY[product] * rng.lognormvariate(0, 0.6), 2)
                status = rng.choices(["closed", "open", "denied"], [70, 18, 12])[0]
                if cdate > date(2025, 10, 1) and status == "closed":
                    status = "open"
                paid = round(claimed * rng.uniform(0.6, 1.0), 2) if status == "closed" else 0.0
                claims.append((claim_id, policy_id, cdate.isoformat(), peril, status, claimed, paid))
                claim_id += 1
            policy_id += 1

    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?)", customers)
    con.executemany("INSERT INTO policies VALUES (?,?,?,?,?,?,?,?)", policies)
    con.executemany("INSERT INTO vehicles VALUES (?,?,?,?,?)", vehicles)
    con.executemany("INSERT INTO claims VALUES (?,?,?,?,?,?,?)", claims)
    con.commit()
    con.close()
    return path


if __name__ == "__main__":
    out = build(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH)
    con = sqlite3.connect(out)
    for t in ["agents", "customers", "policies", "vehicles", "claims"]:
        print(f"{t:10s} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:>6,d} rows")
    print(f"wrote {out}")
