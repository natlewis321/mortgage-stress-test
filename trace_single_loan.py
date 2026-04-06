"""
Detailed month-by-month trace of a single loan through the stress test engine.
Shows all calculations and decision points for audit/review.
"""
import os
import copy
from datetime import date, timedelta
from stress_test_engine import (
    load_boe_scenarios, load_portfolio, SocietyParams,
    calculate_monthly_payment, apply_monthly_amortisation,
    check_product_reversion, update_valuation, calculate_pd,
    calculate_lgd, calculate_ecl, calculate_rwa,
    months_between,
    SEGMENT_BASE_PD, UNEMP_BASELINE, UNEMP_SENSITIVITY,
    HPI_PD_SENSITIVITY, LGD_FLOOR, BTL_LGD_UPLIFT, BTL_TYPES
)

base_dir = os.path.dirname(os.path.abspath(__file__))
boe_file = os.path.join(base_dir, "icaap-scenario- variable-paths.xlsx")
portfolio_file = os.path.join(base_dir, "mortgage_portfolio.csv")

# Load data
scenarios = load_boe_scenarios(boe_file)
scenario = scenarios["Demand shock"]
loans = load_portfolio(portfolio_file)
params = SocietyParams()

# Find our target loan
target_id = "LOAN00247"
loan_orig = [l for l in loans if l.loan_id == target_id][0]
loan = copy.deepcopy(loan_orig)

START_DATE = date(2025, 1, 1)
PROJECTION_MONTHS = 60

# Helper to get macro values (same as engine)
def get_macro(key, target_date):
    dates = scenario["dates"]
    values = scenario[key]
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

def date_for_month(month):
    y = START_DATE.year
    m = START_DATE.month + month - 1
    while m > 12:
        m -= 12
        y += 1
    return date(y, m, 1)

# Initialise HPI reference
snapshot_hpi = get_macro("hpi", START_DATE)
loan.last_revaluation_hpi_ref = snapshot_hpi

# Print initial state
print("=" * 100)
print(f"SINGLE LOAN TRACE: {target_id}")
print(f"Scenario: Demand Shock")
print("=" * 100)
print()
print("INITIAL STATE (Snapshot Date: 2024-12-31)")
print("-" * 60)
print(f"  Loan ID:                {loan.loan_id}")
print(f"  Origination Date:       {loan.origination_date}")
print(f"  Original Balance:       £{loan.original_balance:,.2f}")
print(f"  Current Balance:        £{loan.current_balance:,.2f}")
print(f"  Original Term:          {loan.original_term_months} months ({loan.original_term_months//12} years)")
print(f"  Remaining Term:         {loan.remaining_term_months} months ({loan.remaining_term_months//12}y {loan.remaining_term_months%12}m)")
print(f"  Maturity Date:          {loan.maturity_date}")
print(f"  Repayment Type:         {loan.repayment_type}")
print(f"  IO Amount:              £{loan.io_amount:,.2f}")
print()
print(f"  Product Type:           {loan.product_type}")
print(f"  Interest Rate:          {loan.interest_rate}%")
print(f"  Rate Margin:            {loan.rate_margin}%")
print(f"  Product Start Date:     {loan.product_start_date}")
print(f"  Product End Date:       {loan.product_end_date}")
print(f"  Reversion Type:         {loan.reversion_type}")
print()
print(f"  Original Valuation:     £{loan.original_valuation:,.0f}")
print(f"  Latest Valuation:       £{loan.latest_valuation:,.0f}")
print(f"  Latest Valuation Date:  {loan.latest_valuation_date}")
print(f"  Current Market Value:   £{loan.current_market_value:,.0f}")
print(f"  Original LTV:           {loan.original_ltv}%")
print(f"  Current LTV:            {loan.current_ltv}%")
print()
print(f"  Account Status:         {loan.account_status}")
print(f"  Arrears Months:         {loan.arrears_months}")
print(f"  Arrears Balance:        £{loan.arrears_balance:,.2f}")
print(f"  Monthly Payment:        £{loan.monthly_payment:,.2f}")
print(f"  Borrower Income:        £{loan.borrower_income:,.0f}")
print(f"  Employment Status:      {loan.employment_status}")
print(f"  Property:               {loan.property_type}, {loan.property_postcode}, {loan.property_region}")
print(f"  Lending Type:           {loan.lending_type}")
print(f"  Foreign Currency:       {loan.foreign_currency_income}")
print(f"  Self-build Complete:    {loan.self_build_complete}")
print(f"  Specific Provision:     £{loan.specific_provision:,.2f}")
print()
print(f"  Snapshot HPI:           {snapshot_hpi:.2f}")
print(f"  HPI Reval Reference:    {loan.last_revaluation_hpi_ref:.2f}")
print()

# Society parameters
print("SOCIETY PARAMETERS")
print("-" * 60)
print(f"  SVR Spread over BBR:    {params.svr_spread}%")
print(f"  Swap Margin (5yr):      {params.swap_margin_5yr}%")
print(f"  Forced Sale Discount:   {params.forced_sale_discount*100}%")
print(f"  Possession Costs:       {params.possession_costs*100}%")
print(f"  Months to Possession:   {params.months_to_possession}")
print(f"  Cure Rate (Arrears):    {params.cure_rate_arrears*100}%")
print(f"  Cure Rate (Default):    {params.cure_rate_default*100}%")
print(f"  Pillar 1 Rate:          {params.pillar1_rate*100}%")
print(f"  Pillar 2A Buffer:       {params.pillar2a_buffer*100}%")
print()

# Month-by-month projection
print("=" * 100)
print("MONTH-BY-MONTH PROJECTION")
print("=" * 100)

for month in range(1, PROJECTION_MONTHS + 1):
    proj_date = date_for_month(month)
    quarter = f"Q{(proj_date.month - 1) // 3 + 1} {proj_date.year}"

    if loan.written_off:
        print(f"\nMonth {month:2d} ({proj_date}) - {quarter}: WRITTEN OFF - No further processing")
        continue

    # Get macro values
    bank_rate = get_macro("bank_rate", proj_date)
    unemployment = get_macro("unemployment", proj_date)
    hpi = get_macro("hpi", proj_date)
    gilt_5yr = get_macro("gilt_5yr", proj_date)
    sonia = get_macro("sonia", proj_date)

    # Store pre-month state
    pre_balance = loan.current_balance
    pre_rate = loan.interest_rate
    pre_payment = loan.monthly_payment
    pre_valuation = loan.latest_valuation
    pre_ltv = loan.current_ltv
    pre_status = loan.account_status
    pre_product = loan.product_type
    pre_hpi_ref = loan.last_revaluation_hpi_ref

    print(f"\n{'='*100}")
    print(f"MONTH {month:2d} | {proj_date} | {quarter}")
    print(f"{'='*100}")

    # Macro environment
    print(f"\n  MACRO ENVIRONMENT:")
    print(f"    Bank Rate:       {bank_rate:.2f}%")
    print(f"    Unemployment:    {unemployment:.1f}%")
    print(f"    HPI Index:       {hpi:.2f} (snapshot: {snapshot_hpi:.2f}, change: {(hpi/snapshot_hpi - 1)*100:+.2f}%)")
    print(f"    5yr Gilt Yield:  {gilt_5yr:.2f}%")
    print(f"    SONIA:           {sonia:.2f}%")

    # Step 1: Product reversion
    print(f"\n  STEP 1 - PRODUCT REVERSION CHECK:")
    if loan.product_end_date is None:
        print(f"    Product end date: None (already reverted or SVR)")
        print(f"    -> No reversion needed")
        product_switched = False
    elif loan.reverted:
        print(f"    Already reverted in previous month")
        product_switched = False
    else:
        print(f"    Product end date: {loan.product_end_date}")
        print(f"    Current date:     {proj_date}")
        if proj_date >= loan.product_end_date:
            print(f"    -> PRODUCT HAS EXPIRED")
            print(f"    Reversion type:   {loan.reversion_type}")
            if loan.reversion_type == "SVR":
                new_rate = round(bank_rate + params.svr_spread, 2)
                print(f"    New rate calc:    Bank Rate ({bank_rate:.2f}%) + SVR spread ({params.svr_spread}%) = {new_rate:.2f}%")
            else:
                new_rate = round(gilt_5yr + params.swap_margin_5yr, 2)
                print(f"    New rate calc:    5yr Gilt ({gilt_5yr:.2f}%) + Swap margin ({params.swap_margin_5yr}%) = {new_rate:.2f}%")
            product_switched = check_product_reversion(loan, proj_date, bank_rate, gilt_5yr, params)
            print(f"    Old rate:         {pre_rate:.2f}%")
            print(f"    New rate:         {loan.interest_rate:.2f}%")
            print(f"    Product changed:  {pre_product} -> {loan.product_type}")
            if loan.repayment_type == "Repayment":
                print(f"    Payment recalc:   £{pre_payment:,.2f} -> £{loan.monthly_payment:,.2f}")
        else:
            days_remaining = (loan.product_end_date - proj_date).days
            print(f"    -> Product still active ({days_remaining} days remaining)")
            product_switched = False

    # Step 2: Amortisation
    print(f"\n  STEP 2 - AMORTISATION:")
    if loan.in_possession:
        print(f"    Loan is in possession - no amortisation applied")
        print(f"    Possession month: {loan.possession_month}")
    else:
        balance_before = loan.current_balance
        r_monthly = loan.interest_rate / 100 / 12
        interest_charge = balance_before * r_monthly
        print(f"    Balance before:   £{balance_before:,.2f}")
        print(f"    Monthly rate:     {loan.interest_rate:.2f}% / 12 = {r_monthly*100:.4f}%")
        print(f"    Interest charge:  £{balance_before:,.2f} x {r_monthly:.6f} = £{interest_charge:,.2f}")

        if loan.repayment_type == "Repayment":
            pmt = calculate_monthly_payment(balance_before, loan.interest_rate, loan.remaining_term_months)
            principal = pmt - interest_charge
            print(f"    Annuity payment:  PMT(£{balance_before:,.2f}, {loan.interest_rate:.2f}%, {loan.remaining_term_months}m) = £{pmt:,.2f}")
            print(f"    Principal repaid: £{pmt:,.2f} - £{interest_charge:,.2f} = £{principal:,.2f}")

        apply_monthly_amortisation(loan)
        loan.remaining_term_months = max(0, loan.remaining_term_months - 1)

        print(f"    Balance after:    £{loan.current_balance:,.2f}")
        print(f"    Monthly payment:  £{loan.monthly_payment:,.2f}")
        print(f"    Remaining term:   {loan.remaining_term_months} months")

    # Step 3: Valuation
    print(f"\n  STEP 3 - VALUATION UPDATE:")
    hpi_ratio = hpi / snapshot_hpi
    market_val = pre_valuation * hpi_ratio
    print(f"    Latest valuation:     £{pre_valuation:,.0f} (dated {loan.latest_valuation_date})")
    print(f"    HPI ratio:            {hpi:.2f} / {snapshot_hpi:.2f} = {hpi_ratio:.4f}")
    print(f"    Market value:         £{pre_valuation:,.0f} x {hpi_ratio:.4f} = £{market_val:,.0f}")

    # Check triggers
    val_age = months_between(loan.latest_valuation_date, proj_date)
    print(f"\n    Trigger 1 - Product Switch: {'YES' if product_switched else 'No'}")
    print(f"    Trigger 2 - Valuation Age:  {val_age} months (threshold: 60) -> {'YES' if val_age >= 60 else 'No'}")

    if pre_hpi_ref > 0:
        hpi_decline = (pre_hpi_ref - hpi) / pre_hpi_ref
        print(f"    Trigger 3 - HPI Decline:    Reference HPI: {pre_hpi_ref:.2f}, Current: {hpi:.2f}, Decline: {hpi_decline*100:.2f}% (threshold: 10%) -> {'YES' if hpi_decline >= 0.10 else 'No'}")
    else:
        print(f"    Trigger 3 - HPI Decline:    No reference set")

    update_valuation(loan, proj_date, hpi, snapshot_hpi, product_switched)

    revalued = (loan.latest_valuation != pre_valuation) or (loan.latest_valuation_date != loan_orig.latest_valuation_date and month == 1)
    if loan.latest_valuation != pre_valuation:
        print(f"\n    ** REVALUATION TRIGGERED **")
        print(f"    New valuation:        £{loan.latest_valuation:,.0f}")
        print(f"    New valuation date:   {loan.latest_valuation_date}")
        print(f"    New HPI reference:    {loan.last_revaluation_hpi_ref:.2f}")

    print(f"\n    Current LTV:          £{loan.current_balance:,.2f} / £{loan.latest_valuation:,.0f} = {loan.current_ltv:.1f}%")

    # Step 4: Credit assessment
    print(f"\n  STEP 4 - CREDIT ASSESSMENT:")
    hpi_change = (hpi / snapshot_hpi) - 1.0 if snapshot_hpi > 0 else 0.0
    pd_annual = calculate_pd(loan, unemployment, bank_rate, hpi_change)
    pd_monthly = 1 - (1 - pd_annual) ** (1/12)
    lgd = calculate_lgd(loan, params, hpi_change=hpi_change)
    ead = loan.current_balance + loan.arrears_balance
    ecl = calculate_ecl(loan, pd_annual, lgd)

    # Show PD components (mirrors calculate_pd logic for audit trail)
    import math
    segment_base = SEGMENT_BASE_PD.get(loan.lending_type, 0.0150)

    unemp_mult = math.exp(UNEMP_SENSITIVITY * (unemployment - UNEMP_BASELINE))
    unemp_kicker = 1.0
    if unemployment > 7.0:
        unemp_kicker = 1.0 + 0.15 * (unemployment - 7.0)
        unemp_mult *= unemp_kicker

    if hpi_change < 0:
        hpi_mult = 1.0 + HPI_PD_SENSITIVITY * abs(hpi_change)
    else:
        hpi_mult = max(0.85, 1.0 - 0.5 * HPI_PD_SENSITIVITY * hpi_change)

    ltv_dec = loan.current_ltv / 100
    if ltv_dec > 1.0:
        ltv_mult = 2.5 + (ltv_dec - 1.0) * 5.0
    elif ltv_dec > 0.90:
        ltv_mult = 1.5 + (ltv_dec - 0.90) * 10.0
    elif ltv_dec > 0.75:
        ltv_mult = 1.0 + (ltv_dec - 0.75) * 3.33
    elif ltv_dec > 0.60:
        ltv_mult = 0.8 + (ltv_dec - 0.60) * 1.33
    else:
        ltv_mult = 0.8

    annual_pmt = loan.monthly_payment * 12
    pti = annual_pmt / loan.borrower_income if loan.borrower_income > 0 else 0
    if loan.borrower_income > 0:
        if pti > 0.45:
            afford_mult = 1.5 + (pti - 0.45) * 8.0
        elif pti > 0.35:
            afford_mult = 1.0 + (pti - 0.35) * 5.0
        elif pti > 0.25:
            afford_mult = 0.9 + (pti - 0.25) * 1.0
        else:
            afford_mult = 0.9
    else:
        afford_mult = 1.5

    if loan.arrears_months >= 6:
        arr_mult = 8.0 + (loan.arrears_months - 6) * 1.0
    elif loan.arrears_months >= 3:
        arr_mult = 5.0 + (loan.arrears_months - 3) * 1.0
    elif loan.arrears_months == 2:
        arr_mult = 3.0
    elif loan.arrears_months == 1:
        arr_mult = 2.0
    else:
        arr_mult = 1.0

    emp_mult = {"Employed": 1.0, "Self-Employed": 1.3, "Retired": 0.8}.get(loan.employment_status, 1.0)

    print(f"    PD Calculation (BoE/PRA calibrated):")
    print(f"      Segment:            {loan.lending_type} -> base PD = {segment_base:.4f} ({segment_base*100:.2f}%)")
    print(f"      Unemployment mult:  exp({UNEMP_SENSITIVITY} x ({unemployment:.1f} - {UNEMP_BASELINE})) = {math.exp(UNEMP_SENSITIVITY * (unemployment - UNEMP_BASELINE)):.3f}", end="")
    if unemployment > 7.0:
        print(f" x kicker {unemp_kicker:.3f} = {unemp_mult:.3f}")
    else:
        print(f" = {unemp_mult:.3f}")
    print(f"      HPI multiplier:     HPI change = {hpi_change*100:+.1f}% -> {hpi_mult:.3f}")
    print(f"      LTV multiplier:     LTV = {loan.current_ltv:.1f}% -> {ltv_mult:.3f}")
    print(f"      Affordability:      PTI = £{annual_pmt:,.0f} / £{loan.borrower_income:,.0f} = {pti:.3f} -> {afford_mult:.3f}")
    print(f"      Arrears mult:       {loan.arrears_months}m -> {arr_mult:.1f}")
    print(f"      Employment mult:    {loan.employment_status} -> {emp_mult:.1f}")
    raw_pd = segment_base * unemp_mult * hpi_mult * ltv_mult * afford_mult * arr_mult * emp_mult
    print(f"      Raw PD:             {segment_base:.4f} x {unemp_mult:.3f} x {hpi_mult:.3f} x {ltv_mult:.3f} x {afford_mult:.3f} x {arr_mult:.1f} x {emp_mult:.1f} = {raw_pd:.6f}")
    print(f"      Annual PD:          {pd_annual:.6f} ({pd_annual*100:.4f}%) [floor 0.03%, cap 100%]")
    print(f"      Monthly PD:         1 - (1 - {pd_annual:.6f})^(1/12) = {pd_monthly:.6f} ({pd_monthly*100:.4f}%)")

    print(f"\n    LGD Calculation (BoE/PRA calibrated):")
    prop_val = loan.latest_valuation
    stressed_val = prop_val * (1.0 + hpi_change)
    lgd_prop_val = max(min(prop_val, stressed_val), 0.0)
    forced_sale_val = lgd_prop_val * (1.0 - params.forced_sale_discount)
    lgd_costs = lgd_prop_val * params.possession_costs
    net_recovery = forced_sale_val - lgd_costs
    net_recovery = max(net_recovery, 0.0)
    accrued = loan.current_balance * (loan.interest_rate/100/12) * params.months_to_possession
    total_exp = loan.current_balance + accrued + loan.arrears_balance
    loss = max(0, total_exp - net_recovery)
    base_lgd = loss / total_exp if total_exp > 0 else 0.0
    btl_up = BTL_LGD_UPLIFT if loan.lending_type in BTL_TYPES else 0.0
    final_lgd = max(base_lgd + btl_up, LGD_FLOOR)

    print(f"      Property value:     £{prop_val:,.0f}")
    print(f"      HPI stress:         £{prop_val:,.0f} x (1 + {hpi_change*100:+.1f}%) = £{stressed_val:,.0f}")
    print(f"      Stressed value:     min(£{prop_val:,.0f}, £{stressed_val:,.0f}) = £{lgd_prop_val:,.0f}")
    print(f"      Forced sale disc:   £{lgd_prop_val:,.0f} x (1 - {params.forced_sale_discount*100:.0f}%) = £{forced_sale_val:,.0f}")
    print(f"      Less costs:         £{lgd_prop_val:,.0f} x {params.possession_costs*100:.0f}% = £{lgd_costs:,.0f}")
    print(f"      Net recovery:       £{net_recovery:,.0f}")
    print(f"      Accrued interest:   £{loan.current_balance:,.2f} x {loan.interest_rate:.2f}%/12 x {params.months_to_possession}m = £{accrued:,.2f}")
    print(f"      Total exposure:     £{loan.current_balance:,.2f} + £{accrued:,.2f} + £{loan.arrears_balance:,.2f} = £{total_exp:,.2f}")
    print(f"      Loss:               max(0, £{total_exp:,.2f} - £{net_recovery:,.0f}) = £{loss:,.2f}")
    print(f"      Base LGD:           £{loss:,.2f} / £{total_exp:,.2f} = {base_lgd:.4f} ({base_lgd*100:.2f}%)")
    if btl_up > 0:
        print(f"      BTL uplift:         +{btl_up*100:.0f}pp ({loan.lending_type})")
    print(f"      PRA floor:          {LGD_FLOOR*100:.0f}%")
    print(f"      Final LGD:          {lgd:.4f} ({lgd*100:.2f}%)")

    print(f"\n    ECL:                  PD x LGD x EAD = {pd_annual:.6f} x {lgd:.4f} x £{ead:,.2f} = £{ecl:,.2f}")

    # Step 5: Credit events
    print(f"\n  STEP 5 - CREDIT EVENTS:")
    print(f"    Status before:        {pre_status}")
    seed = hash((loan.loan_id, month)) % (2**31)
    import random
    rng = random.Random(seed)
    # Show the random draw without actually applying it (already applied above conceptually)
    # We'll just report what the engine would do
    print(f"    Random seed:          hash('{loan.loan_id}', {month}) = {seed}")
    if not loan.defaulted and not loan.in_possession:
        if loan.arrears_months > 0:
            draw1 = rng.random()
            print(f"    Cure draw:            {draw1:.4f} (threshold: {params.cure_rate_arrears:.2f}) -> {'CURE' if draw1 < params.cure_rate_arrears else 'No cure'}")
        else:
            draw1 = rng.random()
            print(f"    Default draw:         {draw1:.4f} (threshold: {pd_monthly:.6f}) -> {'ARREARS' if draw1 < pd_monthly else 'No event'}")
    print(f"    Status after:         {loan.account_status}")

    # Step 6: Basel 3.1 RWA
    print(f"\n  STEP 6 - BASEL 3.1 SA RWA:")
    rw, rwa = calculate_rwa(loan)
    capital = rwa * (params.pillar1_rate + params.pillar2a_buffer)
    ead_val = loan.current_balance + loan.arrears_balance
    print(f"    Lending Type:         {loan.lending_type}")
    print(f"    LTV:                  {loan.current_ltv:.1f}%")
    print(f"    Status:               {loan.account_status}")

    is_defaulted = loan.account_status in ("Default", "Possession", "Written Off")
    is_pl = loan.lending_type == "Portfolio Landlord"

    # Effective valuation for self-build
    eff_val = loan.latest_valuation
    if loan.lending_type == "Self-build" and not loan.self_build_complete:
        eff_val = loan.latest_valuation * 0.80
        print(f"    Self-build haircut:   £{loan.latest_valuation:,.0f} x 0.80 = £{eff_val:,.0f}")

    if is_pl:
        print(f"    Treatment:            Portfolio Landlord (MDCFP) - Whole loan Table 6B")
        if is_defaulted:
            prov_ratio = loan.specific_provision / ead_val if ead_val > 0 else 0
            print(f"    Provision ratio:      £{loan.specific_provision:,.0f} / £{ead_val:,.0f} = {prov_ratio:.1%}")
            print(f"    Default RW:           {'100%' if prov_ratio >= 0.20 else '150%'} (Art 127(1){'b' if prov_ratio >= 0.20 else 'a'})")
        else:
            print(f"    Table 6B RW:          {rw*100:.0f}%")
    elif is_defaulted:
        print(f"    Treatment:            Defaulted RRE (Art 127(3)) -> 100%")
    else:
        print(f"    Treatment:            Art 124F Split - 20% up to 55% val, 75% above")
        threshold_55 = eff_val * 0.55
        secured = min(ead_val, threshold_55)
        unsecured = max(0, ead_val - threshold_55)
        rwa_sec = secured * 0.20
        rwa_unsec = unsecured * 0.75
        print(f"    55% of valuation:     £{eff_val:,.0f} x 55% = £{threshold_55:,.0f}")
        print(f"    Secured portion:      min(£{ead_val:,.2f}, £{threshold_55:,.0f}) = £{secured:,.2f} @ 20% = £{rwa_sec:,.2f}")
        if unsecured > 0:
            print(f"    Unsecured portion:    £{ead_val:,.2f} - £{threshold_55:,.0f} = £{unsecured:,.2f} @ 75% = £{rwa_unsec:,.2f}")
        else:
            print(f"    Unsecured portion:    £0.00 (balance within 55% LTV threshold)")

    if loan.foreign_currency_income and not is_defaulted:
        print(f"    FC multiplier:        1.5x applied (Art 123B) -> RWA £{rwa:,.2f}")

    print(f"    Blended Risk Weight:  {rw*100:.1f}%")
    print(f"    EAD:                  £{ead_val:,.2f}")
    print(f"    RWA:                  £{rwa:,.2f}")
    print(f"    Capital (P1+P2A):     £{rwa:,.2f} x ({params.pillar1_rate*100:.0f}% + {params.pillar2a_buffer*100:.1f}%) = £{capital:,.2f}")
    print(f"    ECL Provision:        £{ecl:,.2f}")

    # Monthly summary box
    print(f"\n  {'-'*60}")
    print(f"  MONTH {month:2d} SUMMARY:")
    print(f"    Balance:    £{pre_balance:>12,.2f} -> £{loan.current_balance:>12,.2f}")
    print(f"    Rate:       {pre_rate:>8.2f}%    -> {loan.interest_rate:>8.2f}%")
    print(f"    Payment:    £{pre_payment:>12,.2f} -> £{loan.monthly_payment:>12,.2f}")
    print(f"    Valuation:  £{pre_valuation:>12,.0f} -> £{loan.latest_valuation:>12,.0f}")
    print(f"    LTV:        {pre_ltv:>8.1f}%    -> {loan.current_ltv:>8.1f}%")
    print(f"    Status:     {pre_status:>16s} -> {loan.account_status}")
    print(f"    RWA:        £{rwa:>12,.2f}  |  Capital: £{capital:>10,.2f}  |  ECL: £{ecl:>10,.2f}")

print(f"\n\n{'='*100}")
print(f"PROJECTION COMPLETE FOR {target_id}")
print(f"{'='*100}")
print(f"  Final Balance:          £{loan.current_balance:,.2f}")
print(f"  Final Rate:             {loan.interest_rate:.2f}%")
print(f"  Final LTV:              {loan.current_ltv:.1f}%")
print(f"  Final Status:           {loan.account_status}")
print(f"  Remaining Term:         {loan.remaining_term_months} months")
print(f"  Cumulative Loss:        £{loan.loss_amount:,.2f}")
