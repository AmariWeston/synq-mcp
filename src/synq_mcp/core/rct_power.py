"""
Controlled Pilot Statistical Power & Minimum Detectable Effect (MDE) Calculator
===============================================================================
Standard-library-only (zero scipy) pre-pilot statistical power sizing.
Reports achieved power at an assumed effect AND the Minimum Detectable Effect
at the actual eligible cohort size—both for binary proportion outcomes (e.g.,
re-attendance or bond formation) and optional continuous outcomes (visits/spend).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Inverse standard-normal CDF (Acklam's rational approximation)."""
    if p <= 0.0 or p >= 1.0:
        raise ValueError("p must be in (0, 1)")
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
    )


class RCTPowerCalculator:
    """Two-arm statistical power & MDE calculator for controlled operator pilots."""

    @staticmethod
    def power_two_proportions(n_per_arm: int, p1: float, p2: float, alpha: float = 0.05) -> float:
        """Achieved power for a two-sided two-proportion z-test."""
        if n_per_arm <= 0 or not (0.0 < p1 < 1.0) or not (0.0 < p2 < 1.0):
            return 0.0
        p_avg = (p1 + p2) / 2.0
        se_null = math.sqrt(2.0 * p_avg * (1.0 - p_avg) / n_per_arm)
        se_alt = math.sqrt((p1 * (1.0 - p1) + p2 * (1.0 - p2)) / n_per_arm)
        if se_alt == 0.0:
            return 0.0
        z_alpha = _norm_ppf(1.0 - alpha / 2.0)
        z_beta = (abs(p2 - p1) - z_alpha * se_null) / se_alt
        return round(_norm_cdf(z_beta), 4)

    @staticmethod
    def required_n_per_arm(
        baseline_rate: float,
        absolute_lift_pp: float,
        alpha: float = 0.05,
        target_power: float = 0.80,
    ) -> int:
        """Minimum sample size per arm required to detect absolute_lift_pp (in [0, 1])."""
        p1 = baseline_rate
        p2 = min(0.999, p1 + absolute_lift_pp)
        if p2 <= p1:
            return 0
        z_a = _norm_ppf(1.0 - alpha / 2.0)
        z_b = _norm_ppf(target_power)
        p_avg = (p1 + p2) / 2.0
        num = (z_a * math.sqrt(2.0 * p_avg * (1.0 - p_avg)) + z_b * math.sqrt(p1 * (1.0 - p1) + p2 * (1.0 - p2))) ** 2
        return int(math.ceil(num / ((p2 - p1) ** 2)))

    @staticmethod
    def calculate_statistical_power(
        cohort_size: int,
        baseline_rate: float = 0.20,
        expected_relative_lift: float = 0.50,
        alpha: float = 0.05,
        treatment_split: float = 0.50,
        target_power: float = 0.80,
        outcome_name: str = "re_attendance_or_conversion",
        continuous_baseline_mean: Optional[float] = None,
        continuous_baseline_sd: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Pre-kickoff power & MDE analysis for a controlled pilot."""
        n_treatment = int(cohort_size * treatment_split)
        n_control = cohort_size - n_treatment
        if n_treatment <= 0 or n_control <= 0 or not (0.0 < baseline_rate < 1.0):
            return {
                "is_powered": False,
                "statistical_power": 0.0,
                "cohort_size": cohort_size,
                "recommendation": "Cohort too small or baseline rate invalid. Widen eligibility or pool multiple sites.",
            }

        n_per_arm = min(n_treatment, n_control)
        p1 = baseline_rate
        p2_assumed = min(0.999, p1 * (1.0 + expected_relative_lift))
        power_at_assumed = RCTPowerCalculator.power_two_proportions(n_per_arm, p1, p2_assumed, alpha)

        mde_relative: Optional[float] = None
        mde_absolute: Optional[float] = None
        power_curve: List[Dict[str, float]] = []
        rel = 0.01
        while rel <= 3.5:
            p2 = min(0.999, p1 * (1.0 + rel))
            pw = RCTPowerCalculator.power_two_proportions(n_per_arm, p1, p2, alpha)
            if round(rel * 100) % 20 == 0:
                power_curve.append({"relative_lift": round(rel, 2), "implied_rate": round(p2, 4), "power": pw})
            if mde_relative is None and pw >= target_power:
                mde_relative = round(rel, 3)
                mde_absolute = round(p2 - p1, 4)
            rel += 0.01

        z_a = _norm_ppf(1.0 - alpha / 2.0)
        z_b = _norm_ppf(target_power)
        continuous_mde = None
        if continuous_baseline_mean is not None and continuous_baseline_sd is not None and continuous_baseline_sd > 0:
            abs_mde = (z_a + z_b) * math.sqrt(2.0) * continuous_baseline_sd / math.sqrt(n_per_arm)
            continuous_mde = {
                "absolute_mde": round(abs_mde, 3),
                "relative_mde_pct": round(100.0 * abs_mde / continuous_baseline_mean, 1)
                if continuous_baseline_mean
                else None,
            }

        is_powered = power_at_assumed >= target_power
        if is_powered:
            rec = (
                f"Powered ({power_at_assumed:.0%}) at n={n_per_arm}/arm to detect a "
                f"{expected_relative_lift:.0%} relative lift (MDE: +{mde_absolute:.1%} abs / +{mde_relative:.0%} rel)."
                if mde_absolute is not None and mde_relative is not None
                else f"Powered ({power_at_assumed:.0%}) at n={n_per_arm}/arm."
            )
        else:
            needed_10pp = 2 * RCTPowerCalculator.required_n_per_arm(p1, 0.10, alpha, target_power)
            needed_15pp = 2 * RCTPowerCalculator.required_n_per_arm(p1, 0.15, alpha, target_power)
            rec = (
                f"Underpowered ({power_at_assumed:.0%}) at n={n_per_arm}/arm for a {expected_relative_lift:.0%} relative lift. "
                f"To detect a realistic +15pp lift requires ~{needed_15pp} total members; +10pp requires ~{needed_10pp} "
                f"(multi-site pooling or a longer accrual window is recommended)."
            )

        return {
            "outcome_name": outcome_name,
            "cohort_size": cohort_size,
            "n_treatment": n_treatment,
            "n_control": n_control,
            "n_per_arm_used": n_per_arm,
            "alpha": alpha,
            "target_power": target_power,
            "baseline_rate": round(p1, 4),
            "assumed_relative_lift": expected_relative_lift,
            "assumed_target_rate": round(p2_assumed, 4),
            "statistical_power": power_at_assumed,
            "is_powered": is_powered,
            "mde_absolute_pp": round(mde_absolute * 100.0, 2) if mde_absolute is not None else None,
            "mde_relative_pct": round(mde_relative * 100.0, 1) if mde_relative is not None else None,
            "continuous_mde": continuous_mde,
            "power_curve": power_curve,
            "recommendation": rec,
        }
