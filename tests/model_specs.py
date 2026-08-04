"""One minimal, valid spec per model type, in one place.

Shared by the cross-cutting suites that must exercise EVERY type rather than a chosen few --
the no-fabrication audit in particular. Keeping them here means a new model type is added to the
audit by adding its spec, and `test_the_audit_covers_every_model_type` fails until it is.

Each spec is deliberately the smallest thing that validates: enough to build, no more, so a
failure points at the engine rather than at elaborate fixture data.
"""

P = ["FY2024"]
SPECS = {
 "income_statement": dict(periods=P, sections={"revenue":[{"label":"Rev","values":[100]}],
        "operating_expenses":[{"label":"SGA","values":[40]},
                              {"label":"D&A","values":[10],"role":"da"}]},
        assumptions={"tax_rate":0.25}),
 "balance_sheet": dict(periods=P, sections={"assets":[{"label":"Cash","values":[100],"role":"cash"}],
        "liabilities":[{"label":"AP","values":[30]}],"equity":[{"label":"CS","values":[70]}]}),
 "cash_flow": dict(periods=P, sections={"operating":[{"label":"NI","values":[10]}],
        "investing":[{"label":"Capex","values":[5]}],"financing":[{"label":"Debt","values":[2]}]},
        assumptions={"opening_cash":50}),
 "three_statement": dict(periods=P, sections={"revenue":[{"label":"Rev","values":[100]}],
        "operating_expenses":[{"label":"SGA","values":[40]},
                              {"label":"D&A","values":[10],"role":"da"}],
        "assets":[{"label":"Cash","values":[100],"role":"cash"},
                  {"label":"Plant","values":[200],"role":"ppe"}],
        "liabilities":[{"label":"AP","values":[30]}],
        "equity":[{"label":"RE","values":[70],"role":"retained_earnings"}],
        "operating":[{"label":"NI","values":[10]}],
        # role='capex' and the capex block below are here so the no-fabrication audit actually
        # BUILDS the capex schedule. A block is only audited if some spec exercises it, and the
        # audit is parameterised over this file -- so an optional block nobody added a driver for
        # is silently exempt from the one guarantee the engine exists to keep.
        "investing":[{"label":"Capex","values":[5],"role":"capex"}],
        "financing":[{"label":"Debt","values":[2]}]},
        assumptions={"opening_cash":50,"tax_rate":0.25},
        capex={"opening_ppe":200,"additions":[5],"life":10,"salvage":0,
               "method":"straight_line"}),
 "dcf": dict(periods=P, sections={"revenue":[{"label":"Rev","values":[1000]}]},
        forecast_periods=["FY2025","FY2026"],
        assumptions={"revenue_growth":0.05,"ebit_margin":0.2,"tax_rate":0.25,
                     "capex_pct_revenue":0.04,"da_pct_revenue":0.04,"nwc_pct_revenue":0.02,
                     "wacc":0.09,"terminal_growth":0.02,"net_debt":200,
                     "shares_outstanding":100}),
 "comps": dict(target={"ticker":"AAA","name":"Target","price":10,"shares":100,"revenue":500,
                       "ebitda":100,"ebit":80,"net_income":50,"cash":20,"debt":120},
        peers=[{"ticker":"B","name":"B","price":12,"shares":90,"revenue":400,"ebitda":80,
                "ebit":60,"net_income":40,"cash":10,"debt":100},
               {"ticker":"C","name":"C","price":8,"shares":110,"revenue":600,"ebitda":110,
                "ebit":90,"net_income":55,"cash":30,"debt":150},
               {"ticker":"D","name":"D","price":15,"shares":70,"revenue":350,"ebitda":70,
                "ebit":55,"net_income":35,"cash":25,"debt":80}]),
 "debt_schedule": dict(periods=["FY2025","FY2026"],
        tranches=[{"label":"Revolver","opening":100,"rate":0.06,"amortisation":0.0,"priority":1},
                  {"label":"TLB","opening":400,"rate":0.08,"amortisation":0.01,"priority":2}],
        sections={"cash_available":[{"label":"Free cash flow","values":[80,90]}]},
        assumptions={"minimum_cash":10,"sweep_pct":1.0}),
 "ratios": dict(periods=P, drivers={"revenue":[1000],"cogs":[600],"ebitda":[220],
        "operatingIncome":[180],"netIncome":[80],"interestExpense":[20],"taxExpense":[40],
        "pretaxIncome":[120],"assets":[900],"currentAssets":[400],"inventory":[120],
        "receivables":[150],"payables":[110],"currentLiabilities":[300],"equity":[400],
        "totalDebt":[350],"cash":[90]}),
 "lbo": dict(periods=P, sections={"revenue":[{"label":"Rev","values":[1000]}]},
        forecast_periods=["FY2025","FY2026","FY2027"],
        tranches=[{"label":"TLB","opening":800,"rate":0.08,"amortisation":0.01,"priority":1}],
        assumptions={"entry_multiple":10,"exit_multiple":10,"entry_ebitda":200,
                     "revenue_growth":0.05,"ebitda_margin":0.2,"tax_rate":0.25,
                     "capex_pct_revenue":0.03,"da_pct_revenue":0.03,"nwc_pct_revenue":0.01,
                     "minimum_cash":10,"sweep_pct":1.0,"transaction_fee_pct":0.02}),
 "precedents": dict(transactions=[
        {"acquirer":"A","target":"T1","source":"8-K 2024-01-01","ev":1000,"revenue":500,"ebitda":100},
        {"acquirer":"B","target":"T2","source":"8-K 2024-02-01","ev":1200,"revenue":600,"ebitda":120},
        {"acquirer":"C","target":"T3","source":"8-K 2024-03-01","ev":900,"revenue":450,"ebitda":90}]),
 "merger": dict(acquirer={"name":"Acq","net_income":500,"pretax_income":650,"shares":100,"price":50,
                  "assets":4000,"liabilities":2400},
        target={"name":"Tgt","net_income":100,"pretax_income":130,"shares":40,"price":20,
                "book_equity":300,"assets":900,"liabilities":600},
        assumptions={"offer_price":25,"cash_pct":0.5,"stock_pct":0.3,"debt_pct":0.2,
                     "cost_of_debt":0.06,"interest_on_cash":0.02,"tax_rate":0.25,"synergies":30,
                     "asset_writeup":80,"intangibles":150,"intangible_life":10}),
 "sotp": dict(segments=[{"name":"Regulated","metric":"EBITDA","value":300,"multiple":11,"source":"10-K p.42"},
                        {"name":"Renewables","metric":"EBITDA","value":150,"multiple":14,"source":"10-K p.44"},
                        {"name":"Corporate","metric":"EBITDA","value":-40,"multiple":8,"source":"10-K p.45"}],
        assumptions={"net_debt":1200,"shares_outstanding":200}),
 "credit_capacity": dict(assumptions={"ebitda":1000,"ebit":700,"existing_debt":2500,
        "existing_interest":150,"cash":200,"marginal_rate":0.07,"max_leverage":4.0,
        "min_coverage":3.0}),
 "cash_13week": dict(periods=[f"W{i}" for i in range(1,14)],
        sections={"receipts":[{"label":"Collections","values":[100]*13}],
                  "disbursements":[{"label":"Payroll","values":[120]*6+[90]*7}]},
        assumptions={"opening_cash":150,"minimum_cash":50,"revolver_capacity":100}),
 "variance": dict(lines=[
        {"label":"Revenue","actual":1050,"budget":1000},
        {"label":"Payroll","actual":520,"budget":500,"is_cost":True},
        {"label":"Marketing","actual":80,"budget":100,"is_cost":True}]),
 # Loan terms included (not just cap_rate) so the audit actually BUILDS the debt-service
 # block -- same reasoning as three_statement's capex driver above.
 "real_estate": dict(periods=P, sections={
        "gross_potential_rent":[{"label":"Rent","values":[1200]}],
        "vacancy_credit_loss":[{"label":"Vacancy","values":[60]}],
        "other_income":[{"label":"Parking","values":[30]}],
        "operating_expenses":[{"label":"Opex","values":[450]}]},
        assumptions={"cap_rate":0.06,"loan_amount":8000,"interest_rate":0.055,
                     "amortization_years":25}),
 # hedge_ratio > 0 on one exposure so the audit actually exercises the hedged-value formula,
 # not just the unhedged fallback.
 "fx_hedge": dict(assumptions={"spot_rate":1.08},
        exposures=[{"label":"EUR receivable","currency":"EUR","direction":"receivable",
                    "notional":5000000,"hedge_ratio":0.75,"forward_rate":1.075}]),
 # credit_spread/recovery_rate included so the audit exercises the credit-risk block too.
 "bond_pricing": dict(assumptions={"face_value":1000,"coupon_rate":0.05,"coupons_per_year":2,
        "years_to_maturity":3,"discount_rate":0.06,"credit_spread":0.02,"recovery_rate":0.4}),
 # portfolio_volatility included so the audit exercises the diversified-risk block too.
 "portfolio_var": dict(
        assumptions={"confidence_level":0.95,"time_horizon_days":10,"portfolio_volatility":0.18},
        positions=[{"label":"AAPL","value":5000000,"volatility":0.28},
                   {"label":"TLT","value":3000000,"volatility":0.12}]),
}
