"""Interactive financial loan and repayment calculator for Searchfyi."""

from __future__ import annotations

import math
from typing import Any

FREQ_PERIODS_PER_YEAR = {
    "monthly": 12,
    "quarterly": 4,
    "half_yearly": 2,
}

FREQ_MONTHS_PER_PERIOD = {
    "monthly": 1,
    "quarterly": 3,
    "half_yearly": 6,
}


def calculate_repayment(
    loan_amount: float,
    annual_rate: float,
    tenure_months: int,
    frequency: str = "monthly",
    moratorium_months: int = 0,
    moratorium_mode: str = "interest_only",
) -> dict[str, Any]:
    """Compute an indicative reducing-balance repayment schedule with optional moratorium."""
    principal = max(0.0, float(loan_amount))
    rate_annual = max(0.0, float(annual_rate))
    total_months = max(1, int(tenure_months))
    freq = frequency if frequency in FREQ_PERIODS_PER_YEAR else "monthly"
    m_months = max(0, int(moratorium_months))
    mode = moratorium_mode if moratorium_mode in ("interest_only", "capitalized") else "interest_only"

    periods_per_year = FREQ_PERIODS_PER_YEAR[freq]
    months_per_period = FREQ_MONTHS_PER_PERIOD[freq]

    total_periods = max(1, math.ceil(total_months / months_per_period))
    moratorium_periods = min(total_periods - 1, math.floor(m_months / months_per_period))
    repayment_periods = max(1, total_periods - moratorium_periods)

    period_rate = (rate_annual / 100.0) / periods_per_year

    schedule: list[dict[str, Any]] = []
    balance = principal
    total_interest = 0.0
    total_paid = 0.0

    # Phase 1: Moratorium
    for p_idx in range(1, moratorium_periods + 1):
        interest = balance * period_rate
        if mode == "interest_only":
            installment = interest
            closing = balance
            total_interest += interest
            total_paid += installment
        else:
            # Capitalized moratorium: no cash payment during moratorium, interest added to principal
            installment = 0.0
            closing = balance + interest
            total_interest += interest

        schedule.append(
            {
                "period": p_idx,
                "month_end": p_idx * months_per_period,
                "phase": "Moratorium",
                "opening_balance": round(balance, 2),
                "installment": round(installment, 2),
                "principal_paid": 0.0,
                "interest_paid": round(interest if mode == "interest_only" else 0.0, 2),
                "interest_accrued": round(interest, 2),
                "closing_balance": round(closing, 2),
            }
        )
        balance = closing

    # Phase 2: Principal + Interest Amortization
    effective_principal = balance
    if period_rate == 0:
        base_installment = effective_principal / repayment_periods
    else:
        factor = (1 + period_rate) ** repayment_periods
        base_installment = effective_principal * (period_rate * factor) / (factor - 1)

    for r_idx in range(1, repayment_periods + 1):
        period_num = moratorium_periods + r_idx
        interest = balance * period_rate
        if r_idx == repayment_periods:
            principal_part = balance
            installment = principal_part + interest
            closing = 0.0
        else:
            installment = base_installment
            principal_part = max(0.0, installment - interest)
            closing = max(0.0, balance - principal_part)

        total_interest += interest
        total_paid += installment

        schedule.append(
            {
                "period": period_num,
                "month_end": min(total_months, period_num * months_per_period),
                "phase": "Repayment",
                "opening_balance": round(balance, 2),
                "installment": round(installment, 2),
                "principal_paid": round(principal_part, 2),
                "interest_paid": round(interest, 2),
                "interest_accrued": round(interest, 2),
                "closing_balance": round(closing, 2),
            }
        )
        balance = closing

    return {
        "inputs": {
            "loan_amount": round(principal, 2),
            "annual_rate": round(rate_annual, 2),
            "tenure_months": total_months,
            "frequency": freq,
            "moratorium_months": m_months,
            "moratorium_mode": mode,
        },
        "summary": {
            "installment_amount": round(base_installment, 2),
            "total_interest": round(total_interest, 2),
            "total_repayment": round(total_paid, 2),
            "principal_amount": round(principal, 2),
            "effective_principal_post_moratorium": round(effective_principal, 2),
            "total_periods": total_periods,
            "moratorium_periods": moratorium_periods,
            "repayment_periods": repayment_periods,
        },
        "schedule": schedule,
        "disclaimer": (
            "Indicative estimate only. Actual installments, moratorium interest treatment, "
            "and processing fees vary by scheme guidelines and the sanctioning lending partner / SCA."
        ),
    }
