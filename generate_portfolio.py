"""
Generate a synthetic mortgage portfolio for stress testing.
Creates 500 realistic UK building society mortgage loans.
"""
import random
import csv
from datetime import date, timedelta
import math

random.seed(42)

NUM_LOANS = 500
SNAPSHOT_DATE = date(2024, 12, 31)  # Q4 2024 - last historical quarter in BoE data

# --- Helper functions ---

def random_date(start, end):
    delta = (end - start).days
    return start + timedelta(days=random.randint(0, delta))

def months_between(d1, d2):
    return (d2.year - d1.year) * 12 + (d2.month - d1.month)

def monthly_payment(principal, annual_rate, term_months):
    if annual_rate == 0:
        return principal / term_months
    r = annual_rate / 12
    return principal * r * (1 + r) ** term_months / ((1 + r) ** term_months - 1)

def amortised_balance(original, annual_rate, term_months, months_elapsed):
    if annual_rate == 0:
        return original * (1 - months_elapsed / term_months)
    r = annual_rate / 12
    pmt = monthly_payment(original, annual_rate, term_months)
    if r == 0:
        return original - pmt * months_elapsed
    balance = original * (1 + r) ** months_elapsed - pmt * ((1 + r) ** months_elapsed - 1) / r
    return max(balance, 0)

# --- Portfolio generation parameters ---

# Product types with weights
PRODUCT_TYPES = [
    ("2yr Fixed", 0.30),
    ("5yr Fixed", 0.30),
    ("3yr Fixed", 0.10),
    ("SVR", 0.10),
    ("2yr Tracker", 0.10),
    ("2yr Discount", 0.10),
]

REPAYMENT_TYPES = [
    ("Repayment", 0.75),
    ("Interest Only", 0.15),
    ("Part and Part", 0.10),
]

PROPERTY_TYPES = [
    ("Detached House", 0.20),
    ("Semi-Detached House", 0.25),
    ("Terraced House", 0.25),
    ("Flat", 0.20),
    ("Bungalow", 0.10),
]

EMPLOYMENT_TYPES = [
    ("Employed", 0.70),
    ("Self-Employed", 0.20),
    ("Retired", 0.10),
]

# Lending types with weights (based on typical building society mix)
LENDING_TYPES = [
    ("Residential", 0.55),
    ("BTL", 0.20),
    ("Self-build", 0.05),
    ("Portfolio Landlord", 0.05),
    ("Holiday Let", 0.03),
    ("Shared Ownership", 0.07),
    ("ExPat BTL", 0.03),
    ("ExPat Residential", 0.02),
]

ACCOUNT_STATUSES = [
    ("Performing", 0.92),
    ("Arrears 1m", 0.03),
    ("Arrears 2m", 0.02),
    ("Arrears 3m+", 0.015),
    ("Default", 0.01),
    ("Possession", 0.005),
]

# UK regional postcodes with rough property value multipliers
REGIONS = [
    ("London", ["SW1", "SE1", "E1", "N1", "W1", "NW1", "EC1"], 1.8),
    ("South East", ["GU1", "RG1", "OX1", "CT1", "BN1", "SO1"], 1.3),
    ("South West", ["BS1", "EX1", "BA1", "PL1", "GL1", "DT1"], 1.1),
    ("East", ["CB1", "NR1", "IP1", "CO1", "CM1", "SS1"], 1.15),
    ("East Midlands", ["NG1", "LE1", "DE1", "LN1", "NN1"], 0.85),
    ("West Midlands", ["B1", "CV1", "WV1", "ST1", "WR1"], 0.85),
    ("Yorkshire", ["LS1", "S1", "YO1", "HU1", "BD1", "HG1"], 0.80),
    ("North West", ["M1", "L1", "PR1", "WA1", "CH1", "BL1"], 0.80),
    ("North East", ["NE1", "SR1", "DH1", "TS1", "DL1"], 0.70),
    ("Wales", ["CF1", "SA1", "LL1", "NP1", "SY1"], 0.75),
    ("Scotland", ["EH1", "G1", "AB1", "DD1", "FK1", "KY1"], 0.75),
]

def weighted_choice(choices):
    items, weights = zip(*choices)
    return random.choices(items, weights=weights, k=1)[0]

# --- HPI index for backdating valuations ---
# Simplified annual HPI (indexed Q4 2024 = 100) based on BoE data
HPI_ANNUAL = {
    2015: 66.4, 2016: 73.9, 2017: 77.3, 2018: 79.0,
    2019: 79.6, 2020: 84.2, 2021: 90.3, 2022: 98.5,
    2023: 96.0, 2024: 100.0,
}

def hpi_ratio(year_from, year_to):
    return HPI_ANNUAL.get(year_to, 100) / HPI_ANNUAL.get(year_from, 100)

# --- Generate loans ---

loans = []

for i in range(NUM_LOANS):
    loan_id = f"LOAN{i+1:05d}"

    # Lending type
    lending_type = weighted_choice(LENDING_TYPES)

    # Foreign currency income: only for ExPat types
    foreign_currency_income = lending_type in ("ExPat BTL", "ExPat Residential")

    # Self-build completion: 80% complete, 20% still under construction
    if lending_type == "Self-build":
        self_build_complete = random.random() < 0.80
    else:
        self_build_complete = True

    # Origination date: spread across 2015-2024
    orig_date = random_date(date(2015, 1, 1), date(2024, 6, 30))

    # Original mortgage term: 15-35 years
    orig_term_years = random.choices(
        [15, 20, 25, 30, 35],
        weights=[0.05, 0.15, 0.40, 0.30, 0.10],
        k=1
    )[0]
    orig_term_months = orig_term_years * 12
    maturity_date = orig_date + timedelta(days=orig_term_years * 365)

    # Region and property
    region_name, postcodes, value_mult = random.choice(REGIONS)
    postcode = random.choice(postcodes)
    property_type = weighted_choice(PROPERTY_TYPES)

    # Property value at origination (regional variation)
    base_value = random.gauss(220000, 80000)
    base_value = max(80000, base_value)
    orig_valuation = round(base_value * value_mult, -3)

    # LTV at origination: cluster around 60-90%
    orig_ltv = random.choices(
        [0.50, 0.60, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95],
        weights=[0.05, 0.10, 0.15, 0.20, 0.25, 0.15, 0.08, 0.02],
        k=1
    )[0]
    orig_ltv += random.uniform(-0.03, 0.03)
    orig_ltv = max(0.30, min(0.95, orig_ltv))

    original_balance = round(orig_valuation * orig_ltv, -2)

    # Product type
    product_type = weighted_choice(PRODUCT_TYPES)

    # Interest rate at origination (varies by product and era)
    orig_year = orig_date.year
    if orig_year <= 2017:
        base_rate_env = 0.50
    elif orig_year <= 2021:
        base_rate_env = 0.50
    elif orig_year == 2022:
        base_rate_env = 2.0
    elif orig_year == 2023:
        base_rate_env = 5.0
    else:
        base_rate_env = 4.85

    if product_type == "2yr Fixed":
        product_rate = base_rate_env + random.uniform(0.8, 1.8)
        product_term_months = 24
    elif product_type == "3yr Fixed":
        product_rate = base_rate_env + random.uniform(0.9, 1.9)
        product_term_months = 36
    elif product_type == "5yr Fixed":
        product_rate = base_rate_env + random.uniform(1.0, 2.0)
        product_term_months = 60
    elif product_type == "SVR":
        product_rate = base_rate_env + random.uniform(3.0, 4.5)
        product_term_months = 0  # No product end
    elif product_type == "2yr Tracker":
        margin = random.uniform(0.5, 1.5)
        product_rate = base_rate_env + margin
        product_term_months = 24
    else:  # 2yr Discount
        margin = random.uniform(1.0, 2.0)
        product_rate = base_rate_env + random.uniform(2.0, 3.0)
        product_term_months = 24

    product_rate = round(product_rate, 2)
    product_rate = max(0.5, min(10.0, product_rate))

    # Product start date: either origination or a subsequent product switch
    # Some loans may have had a product switch since origination
    months_since_orig = months_between(orig_date, SNAPSHOT_DATE)

    if product_type == "SVR":
        # SVR loans: product started when previous deal ended
        product_start = random_date(
            max(orig_date, date(2022, 1, 1)),
            date(2024, 9, 30)
        )
        product_end = None
        reversion_type = "SVR"
        rate_margin = round(random.uniform(3.0, 4.5), 2)
    else:
        # Ensure product is currently active
        latest_possible_start = SNAPSHOT_DATE - timedelta(days=30)
        earliest_possible_start = SNAPSHOT_DATE - timedelta(days=product_term_months * 30)

        if earliest_possible_start < orig_date:
            earliest_possible_start = orig_date

        product_start = random_date(earliest_possible_start, latest_possible_start)
        product_end = product_start + timedelta(days=product_term_months * 30)

        if "Fixed" in product_type:
            reversion_type = random.choices(["SVR", "Swap"], weights=[0.4, 0.6], k=1)[0]
        else:
            reversion_type = "SVR"

        if "Tracker" in product_type:
            rate_margin = round(random.uniform(0.5, 1.5), 2)
        elif "Discount" in product_type:
            rate_margin = round(random.uniform(1.0, 2.0), 2)
        else:
            rate_margin = 0.0

    # Repayment type
    repayment_type = weighted_choice(REPAYMENT_TYPES)

    # Interest-only amount for part-and-part
    io_amount = 0
    if repayment_type == "Part and Part":
        io_amount = round(original_balance * random.uniform(0.3, 0.6), -2)
    elif repayment_type == "Interest Only":
        io_amount = original_balance

    # Calculate current balance
    months_elapsed = months_between(orig_date, SNAPSHOT_DATE)
    remaining_term = orig_term_months - months_elapsed
    remaining_term = max(12, remaining_term)

    if repayment_type == "Repayment":
        current_balance = amortised_balance(
            original_balance, product_rate / 100, orig_term_months, months_elapsed
        )
    elif repayment_type == "Interest Only":
        current_balance = original_balance
    else:  # Part and Part
        repayment_portion = original_balance - io_amount
        amort_balance = amortised_balance(
            repayment_portion, product_rate / 100, orig_term_months, months_elapsed
        )
        current_balance = amort_balance + io_amount

    current_balance = round(max(current_balance, 0), 2)

    # Valuation: original valuation adjusted by HPI, with possible revaluation
    orig_year_hpi = min(max(orig_date.year, 2015), 2024)
    current_market_value = round(orig_valuation * hpi_ratio(orig_year_hpi, 2024), -3)

    # Most recent valuation: could be original or a product switch revaluation
    val_date = orig_date
    latest_valuation = orig_valuation

    # If product switched after origination, revalue at product switch
    if product_start > orig_date + timedelta(days=180):
        val_date = product_start
        val_year = min(max(product_start.year, 2015), 2024)
        latest_valuation = round(orig_valuation * hpi_ratio(orig_year_hpi, val_year), -3)

    # Check if valuation is > 5 years old
    if months_between(val_date, SNAPSHOT_DATE) > 60:
        val_date = SNAPSHOT_DATE - timedelta(days=random.randint(0, 365))
        latest_valuation = current_market_value

    current_ltv = round(current_balance / latest_valuation * 100, 1) if latest_valuation > 0 else 0

    # Account status
    account_status = weighted_choice(ACCOUNT_STATUSES)

    arrears_months = 0
    arrears_balance = 0
    if account_status == "Arrears 1m":
        arrears_months = 1
    elif account_status == "Arrears 2m":
        arrears_months = 2
    elif account_status == "Arrears 3m+":
        arrears_months = random.randint(3, 6)
    elif account_status == "Default":
        arrears_months = random.randint(3, 12)
    elif account_status == "Possession":
        arrears_months = random.randint(6, 18)

    if arrears_months > 0:
        pmt = monthly_payment(current_balance, product_rate / 100, remaining_term) if repayment_type == "Repayment" else current_balance * product_rate / 100 / 12
        arrears_balance = round(pmt * arrears_months, 2)

    # Monthly payment
    if repayment_type == "Repayment":
        monthly_pmt = monthly_payment(current_balance, product_rate / 100, remaining_term)
    elif repayment_type == "Interest Only":
        monthly_pmt = current_balance * product_rate / 100 / 12
    else:
        rep_portion = current_balance - io_amount
        monthly_pmt = monthly_payment(rep_portion, product_rate / 100, remaining_term) + io_amount * product_rate / 100 / 12

    monthly_pmt = round(monthly_pmt, 2)

    # Borrower income (for affordability)
    income_mult = random.uniform(3.0, 4.5)
    borrower_income = round(original_balance / income_mult, -2)

    employment_status = weighted_choice(EMPLOYMENT_TYPES)

    loans.append({
        "loan_id": loan_id,
        "origination_date": orig_date.strftime("%Y-%m-%d"),
        "original_balance": round(original_balance, 2),
        "current_balance": current_balance,
        "original_term_months": orig_term_months,
        "remaining_term_months": remaining_term,
        "maturity_date": maturity_date.strftime("%Y-%m-%d"),
        "original_valuation": orig_valuation,
        "latest_valuation": latest_valuation,
        "latest_valuation_date": val_date.strftime("%Y-%m-%d"),
        "current_market_value": current_market_value,
        "original_ltv": round(orig_ltv * 100, 1),
        "current_ltv": current_ltv,
        "product_type": product_type,
        "interest_rate": product_rate,
        "rate_margin": rate_margin,
        "product_start_date": product_start.strftime("%Y-%m-%d"),
        "product_end_date": product_end.strftime("%Y-%m-%d") if product_end else "",
        "reversion_type": reversion_type,
        "repayment_type": repayment_type,
        "io_amount": io_amount,
        "monthly_payment": monthly_pmt,
        "account_status": account_status,
        "arrears_months": arrears_months,
        "arrears_balance": arrears_balance,
        "property_type": property_type,
        "property_postcode": postcode,
        "property_region": region_name,
        "borrower_income": borrower_income,
        "employment_status": employment_status,
        "lending_type": lending_type,
        "foreign_currency_income": foreign_currency_income,
        "self_build_complete": self_build_complete,
        "specific_provision": 0.0,
    })

# Write to CSV
output_path = "mortgage_portfolio.csv"
fieldnames = list(loans[0].keys())

with open(output_path, "w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(loans)

# Print summary statistics
total_balance = sum(l["current_balance"] for l in loans)
avg_ltv = sum(l["current_ltv"] for l in loans) / len(loans)
product_counts = {}
status_counts = {}
repayment_counts = {}
region_counts = {}

lending_counts = {}
for l in loans:
    product_counts[l["product_type"]] = product_counts.get(l["product_type"], 0) + 1
    status_counts[l["account_status"]] = status_counts.get(l["account_status"], 0) + 1
    repayment_counts[l["repayment_type"]] = repayment_counts.get(l["repayment_type"], 0) + 1
    region_counts[l["property_region"]] = region_counts.get(l["property_region"], 0) + 1
    lending_counts[l["lending_type"]] = lending_counts.get(l["lending_type"], 0) + 1

print(f"Portfolio generated: {len(loans)} loans")
print(f"Total current balance: £{total_balance:,.2f}")
print(f"Average current LTV: {avg_ltv:.1f}%")
print(f"\nBy product type:")
for k, v in sorted(product_counts.items(), key=lambda x: -x[1]):
    print(f"  {k}: {v}")
print(f"\nBy repayment type:")
for k, v in sorted(repayment_counts.items(), key=lambda x: -x[1]):
    print(f"  {k}: {v}")
print(f"\nBy account status:")
for k, v in sorted(status_counts.items(), key=lambda x: -x[1]):
    print(f"  {k}: {v}")
print(f"\nBy lending type:")
for k, v in sorted(lending_counts.items(), key=lambda x: -x[1]):
    bal = sum(l["current_balance"] for l in loans if l["lending_type"] == k)
    print(f"  {k}: {v} loans, £{bal:,.0f}")

print(f"\nBy region:")
for k, v in sorted(region_counts.items(), key=lambda x: -x[1]):
    bal = sum(l["current_balance"] for l in loans if l["property_region"] == k)
    print(f"  {k}: {v} loans, £{bal:,.0f}")

fc_count = sum(1 for l in loans if l["foreign_currency_income"])
sb_incomplete = sum(1 for l in loans if l["lending_type"] == "Self-build" and not l["self_build_complete"])
print(f"\nForeign currency income loans: {fc_count}")
print(f"Self-build incomplete: {sb_incomplete}")

print(f"\nSaved to {output_path}")
