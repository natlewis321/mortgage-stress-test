"""
Mortgage Portfolio Capital Stress Testing Engine
Basel 3.1 Standardised Approach

Modules:
1. Amortisation & cashflow projection
2. Product switch / reversion logic
3. Valuation & LTV tracking (3-trigger revaluation)
4. Credit loss model (PD/LGD/EAD)
5. Basel 3.1 SA RWA calculation
6. Scenario runner with BoE macro paths
"""

import csv
import math
import copy
from datetime import date, timedelta
from dataclasses import dataclass, field
from typing import Optional
import pandas as pd


# =============================================================================
# 1. DATA STRUCTURES
# =============================================================================

@dataclass
class Loan:
    loan_id: str
    origination_date: date
    original_balance: float
    current_balance: float
    original_term_months: int
    remaining_term_months: int
    maturity_date: date
    original_valuation: float
    latest_valuation: float
    latest_valuation_date: date
    current_market_value: float
    original_ltv: float
    current_ltv: float
    product_type: str
    interest_rate: float      # current pay rate (%)
    rate_margin: float        # margin over reference rate
    product_start_date: date
    product_end_date: Optional[date]
    reversion_type: str       # "SVR" or "Swap"
    repayment_type: str       # "Repayment", "Interest Only", "Part and Part"
    io_amount: float          # interest-only portion
    monthly_payment: float
    account_status: str
    arrears_months: int
    arrears_balance: float
    property_type: str
    property_postcode: str
    property_region: str
    borrower_income: float
    employment_status: str
    lending_type: str = "Residential"    # Residential, BTL, Self-build, Portfolio Landlord, Holiday Let, Shared Ownership
    foreign_currency_income: bool = False # True if >10% of income assessed in foreign currency
    self_build_complete: bool = True      # False if self-build still under construction
    specific_provision: float = 0.0       # Specific provision amount against the loan

    # Tracking fields for projection
    months_projected: int = 0
    last_revaluation_hpi_ref: float = 0.0  # HPI at last revaluation reference point
    cumulative_hpi_decline_ref: float = 0.0
    defaulted: bool = False
    in_possession: bool = False
    possession_month: int = 0
    written_off: bool = False
    loss_amount: float = 0.0
    reverted: bool = False


@dataclass
class MonthlyResult:
    month: int
    quarter: str
    loan_id: str
    balance: float
    interest_rate: float
    monthly_payment: float
    valuation: float
    current_ltv: float
    status: str
    arrears_balance: float
    risk_weight: float
    rwa: float
    capital_requirement: float
    ecl_provision: float
    product_type: str
    pd_annual: float
    lgd: float


@dataclass
class PortfolioSummary:
    month: int
    quarter: str
    total_balance: float
    total_rwa: float
    total_capital: float
    total_ecl: float
    num_performing: int
    num_arrears: int
    num_defaults: int
    num_possessions: int
    num_written_off: int
    avg_ltv: float
    weighted_avg_rate: float
    cumulative_losses: float
    new_defaults_this_month: int
    new_possessions_this_month: int
    unemployment: float = 0.0
    bank_rate: float = 0.0
    hpi_index: float = 0.0
    hpi_change: float = 0.0
    avg_pd: float = 0.0
    avg_lgd: float = 0.0


# =============================================================================
# 2. MACRO SCENARIO LOADER
# =============================================================================

def load_boe_scenarios(filepath: str) -> dict:
    """Load BoE stress test variable paths and interpolate to monthly."""
    scenarios = {}

    for sheet_name in ["Demand shock", "Supply shock"]:
        df = pd.read_excel(filepath, sheet_name=sheet_name, header=0)

        # Row 0 has column headers; first column is unnamed (quarter labels)
        df = df.rename(columns={df.columns[0]: "quarter"})
        # Drop non-data rows (like "Historical data", "Projections")
        df = df[df["quarter"].astype(str).str.match(r"Q[1-4]\s\d{4}")]
        df = df.reset_index(drop=True)

        # Parse quarter to date (first month of quarter)
        def quarter_to_date(q):
            parts = str(q).split()
            qnum = int(parts[0][1])
            year = int(parts[1])
            month = (qnum - 1) * 3 + 1
            return date(year, month, 1)

        df["date"] = df["quarter"].apply(quarter_to_date)

        quarterly = {
            "dates": df["date"].tolist(),
            "bank_rate": df["Bank Rate"].astype(float).tolist(),
            "unemployment": df["UK unemployment rate"].astype(float).tolist(),
            "hpi": df["UK residential property price index"].astype(float).tolist(),
            "gilt_5yr": df["5-year nominal Gilt yields"].astype(float).tolist(),
            "sonia": df["Overnight SONIA"].astype(float).tolist(),
        }

        # Interpolate quarterly to monthly
        monthly = interpolate_to_monthly(quarterly)
        scenarios[sheet_name] = monthly

    return scenarios


def interpolate_to_monthly(quarterly: dict) -> dict:
    """Linear interpolation of quarterly data to monthly frequency."""
    dates = quarterly["dates"]
    monthly = {"dates": [], "bank_rate": [], "unemployment": [], "hpi": [],
               "gilt_5yr": [], "sonia": []}

    for i in range(len(dates) - 1):
        d1 = dates[i]
        d2 = dates[i + 1]

        for m in range(3):  # 3 months per quarter
            frac = m / 3.0
            month_date = date(d1.year, d1.month, 1) + timedelta(days=m * 30)
            # Adjust to proper month
            new_month = d1.month + m
            new_year = d1.year
            while new_month > 12:
                new_month -= 12
                new_year += 1
            month_date = date(new_year, new_month, 1)

            monthly["dates"].append(month_date)
            for key in ["bank_rate", "unemployment", "hpi", "gilt_5yr", "sonia"]:
                v1 = quarterly[key][i]
                v2 = quarterly[key][i + 1]
                monthly[key].append(v1 + (v2 - v1) * frac)

    # Add last quarter's final month
    last = dates[-1]
    monthly["dates"].append(last)
    for key in ["bank_rate", "unemployment", "hpi", "gilt_5yr", "sonia"]:
        monthly[key].append(quarterly[key][-1])

    return monthly


# =============================================================================
# 3. SOCIETY PARAMETERS
# =============================================================================

@dataclass
class SocietyParams:
    svr_spread: float = 3.75        # SVR = Bank Rate + this spread (%)
    swap_margin_2yr: float = 1.25   # Margin over 2yr swap for new fixed rates
    swap_margin_5yr: float = 1.50   # Margin over 5yr swap for new fixed rates
    forced_sale_discount: float = 0.20   # 20% below market value
    possession_costs: float = 0.06       # 6% of property value (legal, maint, agent)
    months_to_possession: int = 12       # months from default to sale
    cure_rate_arrears: float = 0.15      # monthly probability of curing from arrears
    cure_rate_default: float = 0.03      # monthly probability of curing from default
    pillar1_rate: float = 0.08           # 8% of RWA
    pillar2a_buffer: float = 0.025       # 2.5% additional buffer


# =============================================================================
# 4. AMORTISATION ENGINE
# =============================================================================

def calculate_monthly_payment(balance: float, annual_rate_pct: float, term_months: int) -> float:
    """Standard annuity payment calculation."""
    if term_months <= 0 or balance <= 0:
        return 0.0
    r = annual_rate_pct / 100 / 12
    if r <= 0:
        return balance / term_months
    return balance * r * (1 + r) ** term_months / ((1 + r) ** term_months - 1)


def apply_monthly_amortisation(loan: Loan) -> float:
    """Apply one month of amortisation. Returns the interest charged."""
    r = loan.interest_rate / 100 / 12
    interest = loan.current_balance * r

    if loan.repayment_type == "Interest Only":
        # Balance unchanged, payment = interest only
        loan.monthly_payment = round(interest, 2)
        return interest

    elif loan.repayment_type == "Part and Part":
        # IO portion: interest only; repayment portion: amortising
        io_interest = loan.io_amount * r
        rep_balance = loan.current_balance - loan.io_amount
        if rep_balance > 0 and loan.remaining_term_months > 0:
            rep_payment = calculate_monthly_payment(
                rep_balance, loan.interest_rate, loan.remaining_term_months
            )
            principal = rep_payment - rep_balance * r
            loan.current_balance = max(0, loan.current_balance - principal)
            loan.monthly_payment = round(rep_payment + io_interest, 2)
        else:
            loan.monthly_payment = round(io_interest, 2)
        return interest

    else:  # Repayment
        if loan.remaining_term_months > 0:
            payment = calculate_monthly_payment(
                loan.current_balance, loan.interest_rate, loan.remaining_term_months
            )
            principal = payment - interest
            loan.current_balance = max(0, loan.current_balance - principal)
            loan.monthly_payment = round(payment, 2)
        return interest


# =============================================================================
# 5. PRODUCT SWITCH / REVERSION
# =============================================================================

def check_product_reversion(loan: Loan, projection_date: date,
                            bank_rate: float, gilt_5yr: float,
                            params: SocietyParams) -> bool:
    """Check if product reverts this month. Returns True if reversion happened."""
    if loan.product_end_date is None or loan.reverted:
        return False

    if projection_date >= loan.product_end_date:
        # Product has expired — revert
        if loan.defaulted or loan.account_status in ("Default", "Possession"):
            # Defaulted loans revert to SVR
            loan.interest_rate = round(bank_rate + params.svr_spread, 2)
            loan.product_type = "SVR (Reverted - Default)"
        elif loan.reversion_type == "SVR":
            loan.interest_rate = round(bank_rate + params.svr_spread, 2)
            loan.product_type = "SVR (Reverted)"
        else:
            # Swap-based repricing: use 5yr gilt as swap proxy + margin
            loan.interest_rate = round(gilt_5yr + params.swap_margin_5yr, 2)
            loan.product_type = "Fixed (Reverted to Swap)"

        loan.interest_rate = max(0.1, loan.interest_rate)
        loan.reverted = True
        loan.product_end_date = None

        # Recalculate payment on new rate
        if loan.repayment_type == "Repayment" and loan.remaining_term_months > 0:
            loan.monthly_payment = round(calculate_monthly_payment(
                loan.current_balance, loan.interest_rate, loan.remaining_term_months
            ), 2)

        return True
    return False


# =============================================================================
# 6. VALUATION & LTV TRACKING (3-trigger revaluation)
# =============================================================================

def update_valuation(loan: Loan, projection_date: date, current_hpi: float,
                     snapshot_hpi: float, product_switched: bool) -> None:
    """
    Apply the 3-trigger revaluation logic:
    1. Product switch revaluation
    2. Valuation age >= 5 years
    3. 10% HPI decline from reference point
    """
    # Calculate current market value using HPI
    if snapshot_hpi > 0:
        hpi_ratio = current_hpi / snapshot_hpi
        loan.current_market_value = loan.latest_valuation * hpi_ratio

    revalued = False

    # Trigger 1: Product switch
    if product_switched:
        loan.latest_valuation = round(loan.current_market_value, -2)
        loan.latest_valuation_date = projection_date
        loan.last_revaluation_hpi_ref = current_hpi
        revalued = True

    # Trigger 2: Valuation age >= 5 years
    if not revalued:
        months_since_val = months_between(loan.latest_valuation_date, projection_date)
        if months_since_val >= 60:
            loan.latest_valuation = round(loan.current_market_value, -2)
            loan.latest_valuation_date = projection_date
            loan.last_revaluation_hpi_ref = current_hpi
            revalued = True

    # Trigger 3: 10% HPI decline from reference
    if not revalued and loan.last_revaluation_hpi_ref > 0:
        decline = (loan.last_revaluation_hpi_ref - current_hpi) / loan.last_revaluation_hpi_ref
        if decline >= 0.10:
            loan.latest_valuation = round(loan.current_market_value, -2)
            loan.latest_valuation_date = projection_date
            loan.last_revaluation_hpi_ref = current_hpi
            revalued = True

    # Update LTV
    if loan.latest_valuation > 0:
        loan.current_ltv = round(loan.current_balance / loan.latest_valuation * 100, 1)
    else:
        loan.current_ltv = 100.0


def months_between(d1: date, d2: date) -> int:
    return (d2.year - d1.year) * 12 + (d2.month - d1.month)


# =============================================================================
# 7. CREDIT LOSS MODEL (PD / LGD / EAD)
# =============================================================================

# --- PD/LGD Calibration Constants (BoE/PRA Published Data) ---
#
# Through-the-cycle segment base PDs derived from:
#   - BoE MLAR Q4 2024: UK mortgage arrears rate ~1.3%
#   - BoE FSR: GFC peak arrears (2009) ~2.4%, 1990s peak ~4.0%
#   - PRA calibration requirement: TtC PD must include 1990s-equivalent downturn
#   - Roll-rate from arrears to default applied to derive PD from arrears data
SEGMENT_BASE_PD = {
    "Residential":        0.0120,   # 1.20% TtC
    "BTL":                0.0160,   # Higher: rental void / tenant risk
    "Self-build":         0.0180,   # Construction risk premium
    "Portfolio Landlord": 0.0200,   # Concentration / cashflow dependency
    "Holiday Let":        0.0200,   # Seasonal income volatility
    "Shared Ownership":   0.0180,   # Typically FTB, lower equity buffer
    "ExPat BTL":          0.0200,   # FX + distance risk
    "ExPat Residential":  0.0160,   # FX risk, owner-occupied incentive
}

# Macro sensitivity coefficients
UNEMP_BASELINE = 4.0       # UK baseline unemployment rate (%)
UNEMP_SENSITIVITY = 0.20   # Exponential coefficient for unemployment
# Calibration check: exp(0.20 * (8.5 - 4.0)) = 2.46, with convexity kicker -> ~3.0x

HPI_PD_SENSITIVITY = 1.5   # PD multiplier per unit HPI decline
# Calibration check: at -28% HPI -> multiplier = 1.0 + 1.5 * 0.28 = 1.42x

# LGD parameters
LGD_FLOOR = 0.05           # PRA 5% exposure-level minimum LGD
BTL_LGD_UPLIFT = 0.05      # +5pp for BTL-type lending (PRA DP1/25)
BTL_TYPES = {"BTL", "Portfolio Landlord", "Holiday Let", "ExPat BTL"}


def calculate_pd(loan: Loan, unemployment: float, bank_rate: float,
                 hpi_change: float = 0.0) -> float:
    """
    Annual PD calibrated to BoE/PRA published UK mortgage data.

    Calibration anchors:
    - TtC base PD: 1.2% residential (BoE MLAR arrears + roll-rate)
    - Stress PD at 8.5% unemployment, -28% HPI: ~3.5-4.0% portfolio average
      (PRA requirement to include 1990s-equivalent downturn)
    - GFC anchor: ~2.5-3.0% at 8% unemployment, -18% HPI

    Components:
    1. Segment base PD (through-the-cycle)
    2. Unemployment multiplier (exponential with convexity kicker >7%)
    3. HPI multiplier (equity erosion channel)
    4. LTV multiplier (loan-level collateral risk)
    5. Affordability multiplier (payment-to-income stress)
    6. Arrears multiplier (behavioural indicator)
    7. Employment type multiplier
    """
    # 1. Segment base PD
    segment_base = SEGMENT_BASE_PD.get(loan.lending_type, 0.0150)

    # 2. Unemployment multiplier
    # exp(0.20 * (unemp - 4.0)): 1.0x at 4%, 2.2x at 8%, 2.5x at 8.5%
    unemp_mult = math.exp(UNEMP_SENSITIVITY * (unemployment - UNEMP_BASELINE))
    # Convexity kicker above 7%: captures non-linear stress response
    if unemployment > 7.0:
        unemp_mult *= 1.0 + 0.15 * (unemployment - 7.0)

    # 3. HPI multiplier (equity erosion increases default risk)
    # hpi_change is fractional (e.g. -0.28 for 28% decline)
    if hpi_change < 0:
        hpi_mult = 1.0 + HPI_PD_SENSITIVITY * abs(hpi_change)
    else:
        hpi_mult = max(0.85, 1.0 - 0.5 * HPI_PD_SENSITIVITY * hpi_change)

    # 4. LTV multiplier (loan-level collateral risk)
    ltv = loan.current_ltv / 100
    if ltv > 1.0:
        ltv_mult = 2.5 + (ltv - 1.0) * 5.0   # Negative equity: steep increase
    elif ltv > 0.90:
        ltv_mult = 1.5 + (ltv - 0.90) * 10.0  # 90-100%: elevated
    elif ltv > 0.75:
        ltv_mult = 1.0 + (ltv - 0.75) * 3.33  # 75-90%: moderate
    elif ltv > 0.60:
        ltv_mult = 0.8 + (ltv - 0.60) * 1.33  # 60-75%: below average
    else:
        ltv_mult = 0.8                          # Below 60%: low risk

    # 5. Affordability multiplier (payment-to-income stress)
    annual_payment = loan.monthly_payment * 12
    if loan.borrower_income > 0:
        pti = annual_payment / loan.borrower_income
        if pti > 0.45:
            afford_mult = 1.5 + (pti - 0.45) * 8.0    # Severe stress
        elif pti > 0.35:
            afford_mult = 1.0 + (pti - 0.35) * 5.0    # Moderate stress
        elif pti > 0.25:
            afford_mult = 0.9 + (pti - 0.25) * 1.0    # Mild effect
        else:
            afford_mult = 0.9                           # Comfortable
    else:
        afford_mult = 1.5  # No income data: conservative

    # 6. Arrears multiplier (behavioural indicator)
    if loan.arrears_months >= 6:
        arrears_mult = 8.0 + (loan.arrears_months - 6) * 1.0
    elif loan.arrears_months >= 3:
        arrears_mult = 5.0 + (loan.arrears_months - 3) * 1.0
    elif loan.arrears_months == 2:
        arrears_mult = 3.0
    elif loan.arrears_months == 1:
        arrears_mult = 2.0
    else:
        arrears_mult = 1.0

    # 7. Employment type adjustment
    emp_mult = {"Employed": 1.0, "Self-Employed": 1.3, "Retired": 0.8}
    emp_factor = emp_mult.get(loan.employment_status, 1.0)

    pd = segment_base * unemp_mult * hpi_mult * ltv_mult * afford_mult * arrears_mult * emp_factor
    return min(max(pd, 0.0003), 1.0)  # Floor 3bps (PRA minimum), cap 100%


def calculate_lgd(loan: Loan, params: SocietyParams, months_in_possession: int = 0,
                  hpi_change: float = 0.0) -> float:
    """
    Downturn LGD calibrated to BoE/PRA published data.

    Calibration anchors:
    - PRA minimum 25% HPI decline for downturn LGD (SS11/13)
    - BoE 2025 ACS: 28% HPI decline in demand shock scenario
    - Forced sale discount 20% + possession costs 6% = 26% total haircut
    - PRA 5% LGD floor (exposure-level minimum)
    - BTL uplift +5pp (PRA DP1/25: higher workout costs for investment properties)

    Components:
    1. HPI-stressed property value from scenario path
    2. Forced sale discount and possession costs
    3. Void period depreciation (0.2%/month)
    4. Interest accrual during possession
    5. BTL/investment property uplift
    6. PRA 5% LGD floor
    """
    if loan.current_balance <= 0:
        return LGD_FLOOR

    # 1. Stress property value using HPI scenario path
    stressed_value = loan.latest_valuation * (1.0 + hpi_change)
    property_value = max(min(loan.latest_valuation, stressed_value), 0.0)

    # 2. Forced sale discount and possession costs
    forced_sale_value = property_value * (1.0 - params.forced_sale_discount)
    costs = property_value * params.possession_costs
    net_recovery = forced_sale_value - costs

    # 3. Void period depreciation during possession
    if months_in_possession > 0:
        monthly_depreciation = 0.002  # 0.2% per month void/deterioration
        net_recovery *= (1 - monthly_depreciation) ** months_in_possession

    net_recovery = max(net_recovery, 0.0)

    # 4. Interest accrual during possession (no payments received)
    possession_months = max(months_in_possession, params.months_to_possession)
    accrued_interest = loan.current_balance * (loan.interest_rate / 100 / 12) * possession_months

    # 5. Calculate loss
    total_exposure = loan.current_balance + accrued_interest + loan.arrears_balance
    loss = max(0, total_exposure - net_recovery)
    base_lgd = loss / total_exposure if total_exposure > 0 else 0.0

    # 6. BTL / investment property uplift (+5pp)
    btl_uplift = BTL_LGD_UPLIFT if loan.lending_type in BTL_TYPES else 0.0
    lgd = base_lgd + btl_uplift

    # 7. Apply PRA 5% LGD floor and 100% cap
    return min(max(lgd, LGD_FLOOR), 1.0)


def calculate_ecl(loan: Loan, pd: float, lgd: float) -> float:
    """Expected Credit Loss = PD * LGD * EAD."""
    ead = loan.current_balance + loan.arrears_balance
    return pd * lgd * ead


# =============================================================================
# 8. DEFAULT & POSSESSION PIPELINE
# =============================================================================

def apply_credit_events(loan: Loan, pd: float, params: SocietyParams,
                        rng_seed: int, hpi_change: float = 0.0) -> tuple:
    """
    Apply credit state transitions for one month.
    Returns (new_default, new_possession, loss_this_month).
    """
    import random
    rng = random.Random(rng_seed)

    new_default = False
    new_possession = False
    loss = 0.0

    if loan.written_off or loan.in_possession:
        # Check if possession period complete
        if loan.in_possession:
            loan.possession_month += 1
            if loan.possession_month >= params.months_to_possession:
                # Sale occurs — calculate loss
                lgd = calculate_lgd(loan, params, loan.possession_month, hpi_change)
                loss = lgd * (loan.current_balance + loan.arrears_balance)
                loan.loss_amount = loss
                loan.written_off = True
                loan.in_possession = False
                loan.current_balance = 0
                loan.account_status = "Written Off"
        return new_default, new_possession, loss

    if loan.defaulted:
        # Already in default — chance of cure or move to possession
        if rng.random() < params.cure_rate_default:
            loan.defaulted = False
            loan.account_status = "Performing"
            loan.arrears_months = 0
            loan.arrears_balance = 0
        else:
            # Move to possession
            loan.in_possession = True
            loan.possession_month = 0
            loan.account_status = "Possession"
            new_possession = True
        return new_default, new_possession, loss

    # Performing or in arrears
    monthly_pd = 1 - (1 - pd) ** (1/12)  # Convert annual PD to monthly

    if loan.arrears_months > 0:
        # In arrears — chance of cure, worsen, or default
        if rng.random() < params.cure_rate_arrears:
            loan.arrears_months = max(0, loan.arrears_months - 1)
            if loan.arrears_months == 0:
                loan.account_status = "Performing"
                loan.arrears_balance = 0
        elif rng.random() < monthly_pd * 3:  # Elevated PD for arrears
            if loan.arrears_months >= 3:
                loan.defaulted = True
                loan.account_status = "Default"
                new_default = True
            else:
                loan.arrears_months += 1
                loan.arrears_balance += loan.monthly_payment
                loan.account_status = f"Arrears {loan.arrears_months}m" if loan.arrears_months < 3 else "Arrears 3m+"
    else:
        # Performing — chance of entering arrears
        if rng.random() < monthly_pd:
            loan.arrears_months = 1
            loan.arrears_balance = loan.monthly_payment
            loan.account_status = "Arrears 1m"

    return new_default, new_possession, loss


# =============================================================================
# 9. BASEL 3.1 SA RWA CALCULATION
# =============================================================================

def calculate_rwa(loan: Loan) -> tuple:
    """
    Basel 3.1 SA RWA calculation per PRA CRR3 / PS1/26.

    Treatment depends on lending type and default status:

    1. Residential RRE NOT materially dependent on cashflows
       (Residential, BTL, Self-build, Holiday Let, Shared Ownership, etc.)
       Article 124F — SPLIT treatment:
         - Portion of exposure up to 55% of property value: 20% RW
         - Remainder above 55% of property value: 75% RW (counterparty RW)
       Defaulted (Article 127(3)): 100% RW on whole exposure

    2. Portfolio Landlord — materially dependent on cashflows
       Article 124G / Table 6B — WHOLE LOAN treatment:
         LTV <= 50%:  30%    | 50-60%: 35%  | 60-70%: 45%
         70-80%: 50%  | 80-90%: 65%  | 90-100%: 75%  | >100%: 105%
       Defaulted (Article 127(1)):
         100% if specific provision >= 20% of outstanding
         150% if specific provision < 20% of outstanding

    3. Self-build (incomplete): 0.8x valuation haircut (Article 124D(9))

    4. Foreign currency income (>10%): 1.5x multiplier, max 150% (Article 123B)

    5. Mortgage commitments: 50% conversion factor (Table A1 item 4)

    Returns (blended_rw, rwa, rwa_detail_dict).
    """
    ead = loan.current_balance + loan.arrears_balance
    if ead <= 0:
        return 0.0, 0.0

    # Determine effective valuation (self-build incomplete gets 0.8x haircut)
    effective_valuation = loan.latest_valuation
    if loan.lending_type == "Self-build" and not loan.self_build_complete:
        effective_valuation = loan.latest_valuation * 0.80

    is_defaulted = loan.account_status in ("Default", "Possession", "Written Off")
    is_portfolio_landlord = loan.lending_type == "Portfolio Landlord"

    if is_portfolio_landlord:
        # --- WHOLE LOAN treatment (Article 124G / Table 6B) ---
        if is_defaulted:
            provision_ratio = loan.specific_provision / ead if ead > 0 else 0
            if provision_ratio >= 0.20:
                rw = 1.00   # Article 127(1)(b)
            else:
                rw = 1.50   # Article 127(1)(a)
        else:
            ltv = (ead / effective_valuation * 100) if effective_valuation > 0 else 999
            if ltv <= 50:
                rw = 0.30
            elif ltv <= 60:
                rw = 0.35
            elif ltv <= 70:
                rw = 0.45
            elif ltv <= 80:
                rw = 0.50
            elif ltv <= 90:
                rw = 0.65
            elif ltv <= 100:
                rw = 0.75
            else:
                rw = 1.05

        # Foreign currency multiplier
        if loan.foreign_currency_income and not is_defaulted:
            rw = min(rw * 1.5, 1.50)

        rwa = ead * rw
        return rw, rwa

    else:
        # --- SPLIT treatment (Article 124F) ---
        if is_defaulted:
            # Article 127(3): 100% on whole exposure
            rw = 1.00
            rwa = ead * rw

            # Foreign currency multiplier not applied to defaulted (already 100%)
            return rw, rwa

        # Split: portion up to 55% of property value at 20%, remainder at 75%
        threshold_55 = effective_valuation * 0.55 if effective_valuation > 0 else 0

        secured_portion = min(ead, threshold_55)
        unsecured_portion = max(0, ead - threshold_55)

        rwa_secured = secured_portion * 0.20
        rwa_unsecured = unsecured_portion * 0.75

        rwa = rwa_secured + rwa_unsecured

        # Foreign currency multiplier (Article 123B) — applied to whole RWA
        if loan.foreign_currency_income:
            rwa = rwa * 1.5
            # Cap effective RW at 150%
            if rwa > ead * 1.50:
                rwa = ead * 1.50

        # Blended risk weight for reporting
        rw = rwa / ead if ead > 0 else 0.0

        return rw, rwa


# =============================================================================
# 10. MAIN PROJECTION ENGINE
# =============================================================================

class StressTestEngine:

    def __init__(self, loans: list, scenario: dict, params: SocietyParams = None,
                 projection_months: int = 60, start_date: date = date(2025, 1, 1)):
        self.original_loans = loans
        self.loans = [copy.deepcopy(l) for l in loans]
        self.scenario = scenario
        self.params = params or SocietyParams()
        self.projection_months = projection_months
        self.start_date = start_date

        # Initialise HPI reference for each loan
        snapshot_hpi = self._get_macro_value("hpi", start_date)
        for loan in self.loans:
            if loan.last_revaluation_hpi_ref == 0:
                loan.last_revaluation_hpi_ref = snapshot_hpi

        self.monthly_results = []
        self.portfolio_summaries = []
        self.cumulative_losses = 0.0

    def _get_macro_value(self, key: str, target_date: date) -> float:
        """Get interpolated macro value for a given date."""
        dates = self.scenario["dates"]
        values = self.scenario[key]

        if target_date <= dates[0]:
            return values[0]
        if target_date >= dates[-1]:
            return values[-1]

        for i in range(len(dates) - 1):
            if dates[i] <= target_date <= dates[i + 1]:
                days_total = (dates[i + 1] - dates[i]).days
                days_elapsed = (target_date - dates[i]).days
                if days_total == 0:
                    return values[i]
                frac = days_elapsed / days_total
                return values[i] + (values[i + 1] - values[i]) * frac

        return values[-1]

    def _date_for_month(self, month: int) -> date:
        """Get projection date for month number."""
        y = self.start_date.year
        m = self.start_date.month + month - 1
        while m > 12:
            m -= 12
            y += 1
        return date(y, m, 1)

    def _quarter_label(self, d: date) -> str:
        q = (d.month - 1) // 3 + 1
        return f"Q{q} {d.year}"

    def run(self) -> None:
        """Run the full projection."""
        print(f"Running {self.projection_months}-month stress test projection...")
        print(f"Portfolio: {len(self.loans)} loans")
        print(f"Start date: {self.start_date}")
        print()

        snapshot_hpi = self._get_macro_value("hpi", self.start_date)

        for month in range(1, self.projection_months + 1):
            proj_date = self._date_for_month(month)
            quarter = self._quarter_label(proj_date)

            # Get macro values for this month
            bank_rate = self._get_macro_value("bank_rate", proj_date)
            unemployment = self._get_macro_value("unemployment", proj_date)
            hpi = self._get_macro_value("hpi", proj_date)
            gilt_5yr = self._get_macro_value("gilt_5yr", proj_date)
            hpi_change = (hpi / snapshot_hpi) - 1.0 if snapshot_hpi > 0 else 0.0

            month_defaults = 0
            month_possessions = 0
            month_losses = 0

            for loan in self.loans:
                if loan.written_off:
                    continue

                # 1. Product reversion check
                product_switched = check_product_reversion(
                    loan, proj_date, bank_rate, gilt_5yr, self.params
                )

                # 2. Amortisation
                if not loan.in_possession:
                    apply_monthly_amortisation(loan)
                    loan.remaining_term_months = max(0, loan.remaining_term_months - 1)

                # 3. Valuation update
                update_valuation(loan, proj_date, hpi, snapshot_hpi, product_switched)

                # 4. Credit events
                pd = calculate_pd(loan, unemployment, bank_rate, hpi_change)
                seed = hash((loan.loan_id, month)) % (2**31)
                new_def, new_poss, loss = apply_credit_events(loan, pd, self.params, seed, hpi_change)

                if new_def:
                    month_defaults += 1
                if new_poss:
                    month_possessions += 1
                if loss > 0:
                    month_losses += loss
                    self.cumulative_losses += loss

                # 5. Calculate RWA & capital
                rw, rwa = calculate_rwa(loan)
                capital = rwa * (self.params.pillar1_rate + self.params.pillar2a_buffer)

                # 6. ECL provision
                lgd = calculate_lgd(loan, self.params, hpi_change=hpi_change)
                ecl = calculate_ecl(loan, pd, lgd)

                # Store monthly result
                self.monthly_results.append(MonthlyResult(
                    month=month, quarter=quarter, loan_id=loan.loan_id,
                    balance=loan.current_balance, interest_rate=loan.interest_rate,
                    monthly_payment=loan.monthly_payment, valuation=loan.latest_valuation,
                    current_ltv=loan.current_ltv, status=loan.account_status,
                    arrears_balance=loan.arrears_balance, risk_weight=rw, rwa=rwa,
                    capital_requirement=capital, ecl_provision=ecl,
                    product_type=loan.product_type, pd_annual=pd, lgd=lgd
                ))

                loan.months_projected = month

            # Portfolio summary
            active = [l for l in self.loans if not l.written_off]
            performing = [l for l in active if l.account_status == "Performing"]
            arrears = [l for l in active if "Arrears" in l.account_status]
            defaults = [l for l in active if l.account_status == "Default"]
            possessions = [l for l in active if l.account_status == "Possession"]
            written_off = [l for l in self.loans if l.written_off]

            total_bal = sum(l.current_balance for l in active)
            total_rwa = sum(calculate_rwa(l)[1] for l in active)
            total_capital = total_rwa * (self.params.pillar1_rate + self.params.pillar2a_buffer)
            total_ecl = sum(
                calculate_ecl(l, calculate_pd(l, unemployment, bank_rate, hpi_change),
                              calculate_lgd(l, self.params, hpi_change=hpi_change))
                for l in active
            )

            avg_ltv = sum(l.current_ltv for l in active) / len(active) if active else 0
            wav_rate = (sum(l.interest_rate * l.current_balance for l in active) / total_bal
                        if total_bal > 0 else 0)

            # Portfolio-average PD and LGD
            pds = [calculate_pd(l, unemployment, bank_rate, hpi_change) for l in active]
            lgds = [calculate_lgd(l, self.params, hpi_change=hpi_change) for l in active]
            avg_pd = sum(pds) / len(pds) if pds else 0
            avg_lgd = sum(lgds) / len(lgds) if lgds else 0

            summary = PortfolioSummary(
                month=month, quarter=quarter,
                total_balance=total_bal, total_rwa=total_rwa,
                total_capital=total_capital, total_ecl=total_ecl,
                num_performing=len(performing), num_arrears=len(arrears),
                num_defaults=len(defaults), num_possessions=len(possessions),
                num_written_off=len(written_off), avg_ltv=avg_ltv,
                weighted_avg_rate=wav_rate, cumulative_losses=self.cumulative_losses,
                new_defaults_this_month=month_defaults,
                new_possessions_this_month=month_possessions,
                unemployment=unemployment, bank_rate=bank_rate,
                hpi_index=hpi, hpi_change=hpi_change,
                avg_pd=avg_pd, avg_lgd=avg_lgd
            )
            self.portfolio_summaries.append(summary)

            # Progress output every quarter
            if month % 3 == 0:
                print(f"  {quarter}: Balance £{total_bal:,.0f} | "
                      f"RWA £{total_rwa:,.0f} | Capital £{total_capital:,.0f} | "
                      f"ECL £{total_ecl:,.0f} | Defaults {len(defaults)} | "
                      f"Avg LTV {avg_ltv:.1f}% | WAR {wav_rate:.2f}%")

        print(f"\nProjection complete. Cumulative losses: £{self.cumulative_losses:,.0f}")

    def export_results(self, output_dir: str = ".") -> None:
        """Export results to CSV files."""
        # Portfolio summary
        summary_path = f"{output_dir}/stress_test_portfolio_summary.csv"
        with open(summary_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "Month", "Quarter", "Total Balance", "Total RWA", "Total Capital Req",
                "Total ECL", "Performing", "Arrears", "Defaults", "Possessions",
                "Written Off", "Avg LTV", "Weighted Avg Rate", "Cumulative Losses",
                "New Defaults", "New Possessions",
                "Unemployment", "Bank Rate", "HPI Index", "HPI Change",
                "Avg PD", "Avg LGD"
            ])
            for s in self.portfolio_summaries:
                writer.writerow([
                    s.month, s.quarter, round(s.total_balance, 2), round(s.total_rwa, 2),
                    round(s.total_capital, 2), round(s.total_ecl, 2),
                    s.num_performing, s.num_arrears, s.num_defaults, s.num_possessions,
                    s.num_written_off, round(s.avg_ltv, 1), round(s.weighted_avg_rate, 2),
                    round(s.cumulative_losses, 2), s.new_defaults_this_month,
                    s.new_possessions_this_month,
                    round(s.unemployment, 2), round(s.bank_rate, 2),
                    round(s.hpi_index, 2), round(s.hpi_change, 4),
                    round(s.avg_pd, 6), round(s.avg_lgd, 4)
                ])
        print(f"Portfolio summary saved to: {summary_path}")

        # Loan-level detail (quarterly snapshots only to manage file size)
        detail_path = f"{output_dir}/stress_test_loan_detail.csv"
        with open(detail_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "Month", "Quarter", "Loan ID", "Balance", "Interest Rate",
                "Monthly Payment", "Valuation", "Current LTV", "Status",
                "Arrears Balance", "Risk Weight", "RWA", "Capital Req",
                "ECL Provision", "Product Type", "Annual PD", "LGD"
            ])
            for r in self.monthly_results:
                if r.month % 3 == 0 or r.month == 1:  # Quarterly + month 1
                    writer.writerow([
                        r.month, r.quarter, r.loan_id, round(r.balance, 2),
                        round(r.interest_rate, 2), round(r.monthly_payment, 2),
                        round(r.valuation, 2), round(r.current_ltv, 1), r.status,
                        round(r.arrears_balance, 2), round(r.risk_weight, 4),
                        round(r.rwa, 2), round(r.capital_requirement, 2),
                        round(r.ecl_provision, 2), r.product_type,
                        round(r.pd_annual, 6), round(r.lgd, 4)
                    ])
        print(f"Loan detail saved to: {detail_path}")


# =============================================================================
# 11. PORTFOLIO LOADER
# =============================================================================

def load_portfolio(filepath: str) -> list:
    """Load mortgage portfolio from CSV."""
    loans = []
    with open(filepath, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            loan = Loan(
                loan_id=row["loan_id"],
                origination_date=date.fromisoformat(row["origination_date"]),
                original_balance=float(row["original_balance"]),
                current_balance=float(row["current_balance"]),
                original_term_months=int(row["original_term_months"]),
                remaining_term_months=int(row["remaining_term_months"]),
                maturity_date=date.fromisoformat(row["maturity_date"]),
                original_valuation=float(row["original_valuation"]),
                latest_valuation=float(row["latest_valuation"]),
                latest_valuation_date=date.fromisoformat(row["latest_valuation_date"]),
                current_market_value=float(row["current_market_value"]),
                original_ltv=float(row["original_ltv"]),
                current_ltv=float(row["current_ltv"]),
                product_type=row["product_type"],
                interest_rate=float(row["interest_rate"]),
                rate_margin=float(row["rate_margin"]),
                product_start_date=date.fromisoformat(row["product_start_date"]),
                product_end_date=date.fromisoformat(row["product_end_date"]) if row["product_end_date"] else None,
                reversion_type=row["reversion_type"],
                repayment_type=row["repayment_type"],
                io_amount=float(row["io_amount"]),
                monthly_payment=float(row["monthly_payment"]),
                account_status=row["account_status"],
                arrears_months=int(row["arrears_months"]),
                arrears_balance=float(row["arrears_balance"]),
                property_type=row["property_type"],
                property_postcode=row["property_postcode"],
                property_region=row["property_region"],
                borrower_income=float(row["borrower_income"]),
                employment_status=row["employment_status"],
                lending_type=row.get("lending_type", "Residential"),
                foreign_currency_income=row.get("foreign_currency_income", "False").lower() == "true",
                self_build_complete=row.get("self_build_complete", "True").lower() == "true",
                specific_provision=float(row.get("specific_provision", 0)),
            )
            loans.append(loan)
    return loans


# =============================================================================
# 12. MAIN
# =============================================================================

def main():
    import os

    base_dir = os.path.dirname(os.path.abspath(__file__))
    boe_file = os.path.join(base_dir, "temp_copy.xlsx")

    if not os.path.exists(boe_file):
        boe_file = os.path.join(base_dir, "icaap-scenario- variable-paths.xlsx")

    portfolio_file = os.path.join(base_dir, "mortgage_portfolio.csv")

    print("=" * 80)
    print("MORTGAGE PORTFOLIO CAPITAL STRESS TEST")
    print("Basel 3.1 Standardised Approach")
    print("=" * 80)
    print()

    # Load data
    print("Loading BoE scenario data...")
    scenarios = load_boe_scenarios(boe_file)
    print(f"  Loaded scenarios: {list(scenarios.keys())}")

    print("Loading mortgage portfolio...")
    loans = load_portfolio(portfolio_file)
    print(f"  Loaded {len(loans)} loans")
    print()

    # Society parameters
    params = SocietyParams()

    # Run both scenarios
    for scenario_name, scenario_data in scenarios.items():
        print("=" * 80)
        print(f"SCENARIO: {scenario_name.upper()}")
        print("=" * 80)
        print()

        engine = StressTestEngine(
            loans=loans,
            scenario=scenario_data,
            params=params,
            projection_months=60,
            start_date=date(2025, 1, 1)
        )
        engine.run()

        # Export with scenario name in filename
        safe_name = scenario_name.lower().replace(" ", "_")
        engine.export_results(base_dir)

        # Rename output files to include scenario
        for old_name, new_name in [
            ("stress_test_portfolio_summary.csv", f"stress_test_{safe_name}_summary.csv"),
            ("stress_test_loan_detail.csv", f"stress_test_{safe_name}_detail.csv"),
        ]:
            old_path = os.path.join(base_dir, old_name)
            new_path = os.path.join(base_dir, new_name)
            if os.path.exists(new_path):
                os.remove(new_path)
            if os.path.exists(old_path):
                os.rename(old_path, new_path)
                print(f"  -> {new_name}")

        print()

    print("=" * 80)
    print("STRESS TEST COMPLETE")
    print("=" * 80)


if __name__ == "__main__":
    main()
